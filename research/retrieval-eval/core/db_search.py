"""Live PostgreSQL (pgvector + Turkish FTS) & Retrieval.API search/eval engine."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd
import psycopg2
from psycopg2.extras import RealDictCursor
from rank_bm25 import BM25Okapi

EVAL_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = Path(__file__).resolve().parents[3]
INGESTOR_ENV_PATH = REPO_ROOT / "catalog-ingestor" / ".env"
STAGE1_CACHE_PATH = EVAL_ROOT / ".cache_stage1.json"
_TOKEN_RE = re.compile(r"[a-zçğıöşü0-9]+")

RSF_MODE_ALPHAS: dict[str, float] = {
    "balanced": 0.55,
    "exact": 0.35,
    "semantic": 0.75,
}
_KIDS_MARKERS = ("çocuk", "cocuk", "bebek")

_ENSURE_SEARCH_INDEX_STATEMENTS = [
    "ALTER TABLE product_models ADD COLUMN IF NOT EXISTS search_tsv tsvector;",
    """
    CREATE OR REPLACE FUNCTION product_models_search_tsv_trigger() RETURNS trigger AS $$
    BEGIN
        NEW.search_tsv :=
            setweight(to_tsvector('turkish', COALESCE(NEW.name, '')), 'A') ||
            setweight(to_tsvector('turkish', COALESCE(NEW.category_path, '') || ' ' || COALESCE(NEW.fabric, '')), 'B') ||
            setweight(jsonb_to_tsvector('turkish', COALESCE(NEW.attributes, '{}'::jsonb), '["string"]'), 'C') ||
            setweight(to_tsvector('turkish', COALESCE(NEW.description, '')), 'D');
        RETURN NEW;
    END
    $$ LANGUAGE plpgsql;
    """,
    "DROP TRIGGER IF EXISTS trg_product_models_search_tsv ON product_models;",
    """
    CREATE TRIGGER trg_product_models_search_tsv
        BEFORE INSERT OR UPDATE OF name, category_path, fabric, attributes, description
        ON product_models
        FOR EACH ROW
        EXECUTE FUNCTION product_models_search_tsv_trigger();
    """,
    """
    UPDATE product_models
    SET search_tsv =
        setweight(to_tsvector('turkish', COALESCE(name, '')), 'A') ||
        setweight(to_tsvector('turkish', COALESCE(category_path, '') || ' ' || COALESCE(fabric, '')), 'B') ||
        setweight(jsonb_to_tsvector('turkish', COALESCE(attributes, '{}'::jsonb), '["string"]'), 'C') ||
        setweight(to_tsvector('turkish', COALESCE(description, '')), 'D')
    WHERE search_tsv IS NULL;
    """,
    "CREATE INDEX IF NOT EXISTS idx_product_models_search_tsv ON product_models USING GIN (search_tsv);",
    "CREATE INDEX IF NOT EXISTS idx_product_models_gender ON product_models (gender);",
    "CREATE INDEX IF NOT EXISTS idx_product_variants_price ON product_variants (price);",
]
_ENSURE_HNSW_INDEX_SQL = (
    "CREATE INDEX IF NOT EXISTS idx_product_models_embedding ON product_models USING hnsw (embedding vector_cosine_ops);"
)


def _build_filter_sql(
    gender: str | None = None,
    category: str | None = None,
    colors: list[str] | None = None,
    size: str | None = None,
    min_price: float | None = None,
    max_price: float | None = None,
) -> tuple[list[str], list[Any]]:
    where_parts: list[str] = []
    params: list[Any] = []
    if gender and gender.strip():
        where_parts.append("pm.gender ILIKE %s")
        params.append(gender.strip())
    if category and category.strip():
        where_parts.append("pm.category_path ILIKE %s")
        params.append(f"%{category.strip()}%")

    variant_parts: list[str] = []
    clean_colors = [c.strip() for c in (colors or []) if c and c.strip()]
    if clean_colors:
        color_preds = ["pv.color ILIKE %s" for _ in clean_colors]
        variant_parts.append(f"({' OR '.join(color_preds)})")
        params.extend(f"%{c}%" for c in clean_colors)
    if size and size.strip():
        variant_parts.append(
            "EXISTS (SELECT 1 FROM jsonb_array_elements_text(pv.sizes) AS s WHERE LOWER(s) = LOWER(%s))"
        )
        params.append(size.strip())
    if min_price is not None and min_price > 0:
        variant_parts.append("pv.price >= %s")
        params.append(min_price)
    if max_price is not None and max_price > 0:
        variant_parts.append("pv.price <= %s")
        params.append(max_price)

    if variant_parts:
        where_parts.append(
            f"EXISTS (SELECT 1 FROM product_variants pv WHERE pv.model_group_id = pm.model_group_id AND {' AND '.join(variant_parts)})"
        )
    return where_parts, params


def _build_fts_sql(
    where_parts: list[str],
    *,
    fts_mode: str = "or_weighted",
    use_indexed_tsv: bool = True,
) -> str:
    if fts_mode == "strict_and":
        tsv_expr = (
            "to_tsvector('turkish', "
            "COALESCE(pm.name, '') || ' ' || "
            "COALESCE(pm.category_path, '') || ' ' || "
            "COALESCE(pm.fabric, '') || ' ' || "
            "COALESCE(pm.description, ''))"
        )
        all_where = [*where_parts, f"{tsv_expr} @@ q.tsq"]
        return f"""
            WITH q AS (
                SELECT websearch_to_tsquery('turkish', %s) AS tsq
            )
            SELECT pm.model_group_id,
                   ts_rank_cd({tsv_expr}, q.tsq) AS rank_score
            FROM product_models pm, q
            WHERE {' AND '.join(all_where)}
            ORDER BY rank_score DESC
            LIMIT %s;
        """

    if use_indexed_tsv:
        all_where = [*where_parts, "q.tsq_or IS NOT NULL", "pm.search_tsv @@ q.tsq_or"]
        return f"""
            WITH q AS (
                SELECT
                    plainto_tsquery('turkish', %s) AS tsq_and,
                    to_tsquery(
                        'turkish',
                        NULLIF(replace(plainto_tsquery('turkish', %s)::text, ''' & ''', ''' | '''), '')
                    ) AS tsq_or
            )
            SELECT
                pm.model_group_id,
                (
                    ts_rank(pm.search_tsv, q.tsq_or, 32)
                    + CASE WHEN pm.search_tsv @@ q.tsq_and THEN 1.0 ELSE 0.0 END
                ) AS rank_score
            FROM product_models pm, q
            WHERE {' AND '.join(all_where)}
            ORDER BY rank_score DESC
            LIMIT %s;
        """

    doc_where = f"WHERE {' AND '.join(where_parts)}" if where_parts else ""
    return f"""
        WITH q AS (
            SELECT
                plainto_tsquery('turkish', %s) AS tsq_and,
                to_tsquery(
                    'turkish',
                    NULLIF(replace(plainto_tsquery('turkish', %s)::text, ''' & ''', ''' | '''), '')
                ) AS tsq_or
        ),
        docs AS (
            SELECT
                pm.model_group_id,
                setweight(to_tsvector('turkish', COALESCE(pm.name, '')), 'A') ||
                setweight(to_tsvector('turkish', COALESCE(pm.category_path, '') || ' ' || COALESCE(pm.fabric, '')), 'B') ||
                setweight(jsonb_to_tsvector('turkish', COALESCE(pm.attributes, '{{}}'::jsonb), '["string"]'), 'C') ||
                setweight(to_tsvector('turkish', COALESCE(pm.description, '')), 'D') AS tsv
            FROM product_models pm
            {doc_where}
        )
        SELECT
            d.model_group_id,
            (
                ts_rank(d.tsv, q.tsq_or, 32)
                + CASE WHEN d.tsv @@ q.tsq_and THEN 1.0 ELSE 0.0 END
            ) AS rank_score
        FROM docs d, q
        WHERE q.tsq_or IS NOT NULL
          AND d.tsv @@ q.tsq_or
        ORDER BY rank_score DESC
        LIMIT %s;
    """


def check_search_tsv_ready(db_cfg: dict[str, Any]) -> tuple[bool, bool]:
    """Return (has_search_tsv_column, has_gin_index) for product_models."""
    conn_kwargs = {**db_cfg, "connect_timeout": int(db_cfg.get("connect_timeout", 5))}
    try:
        with psycopg2.connect(**conn_kwargs) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_schema = 'public'
                          AND table_name = 'product_models'
                          AND column_name = 'search_tsv'
                    ),
                    EXISTS (
                        SELECT 1 FROM pg_indexes
                        WHERE schemaname = 'public'
                          AND tablename = 'product_models'
                          AND indexname = 'idx_product_models_search_tsv'
                    );
                    """
                )
                row = cur.fetchone()
                return bool(row[0]), bool(row[1])
    except Exception:
        return False, False


def ensure_search_tsv_index(db_cfg: dict[str, Any]) -> None:
    """Create search_tsv column, trigger, backfill, and GIN/B-Tree/HNSW indexes idempotently."""
    conn_kwargs = {**db_cfg, "connect_timeout": int(db_cfg.get("connect_timeout", 10))}
    with psycopg2.connect(**conn_kwargs) as conn:
        with conn.cursor() as cur:
            for stmt in _ENSURE_SEARCH_INDEX_STATEMENTS:
                cur.execute(stmt)
        conn.commit()
        try:
            with conn.cursor() as cur:
                cur.execute(_ENSURE_HNSW_INDEX_SQL)
            conn.commit()
        except Exception:
            conn.rollback()


def _tr_lower(text: str) -> str:
    return text.replace("İ", "i").replace("I", "ı").lower()


def _read_env_file(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    try:
        from dotenv import dotenv_values  # type: ignore

        return {k: str(v) for k, v in dotenv_values(path).items() if v is not None}
    except Exception:
        out: dict[str, str] = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            k, v = stripped.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
        return out


def load_default_config() -> tuple[dict[str, Any], str]:
    """Load DB config and Retrieval.API URL from env -> catalog-ingestor/.env -> defaults."""
    file_env = _read_env_file(INGESTOR_ENV_PATH)

    def _pick(eval_key: str, ing_key: str, default: str) -> str:
        return os.environ.get(eval_key) or file_env.get(ing_key) or default

    db_cfg: dict[str, Any] = {
        "host": _pick("EVAL_DB_HOST", "INGESTOR_DB_HOST", "localhost"),
        "port": int(_pick("EVAL_DB_PORT", "INGESTOR_DB_PORT", "5432")),
        "dbname": _pick("EVAL_DB_NAME", "INGESTOR_DB_NAME", "catalogdb"),
        "user": _pick("EVAL_DB_USER", "INGESTOR_DB_USER", "postgres"),
        "password": _pick("EVAL_DB_PASSWORD", "INGESTOR_DB_PASSWORD", "admin123"),
        "connect_timeout": 5,
    }
    retrieval_url = _pick("EVAL_RETRIEVAL_API_URL", "INGESTOR_RETRIEVAL_API_URL", "http://127.0.0.1:8000").rstrip("/")
    return db_cfg, retrieval_url


def _parse_json_obj(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return default
    return default


def fetch_catalog_models(db_cfg: dict[str, Any]) -> pd.DataFrame:
    """Load all product models + aggregated variants from PostgreSQL catalogdb."""
    conn_kwargs = {**db_cfg, "connect_timeout": int(db_cfg.get("connect_timeout", 5))}
    with psycopg2.connect(**conn_kwargs) as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT model_group_id, representative_product_id, name, brand, gender,
                       category_path, fabric, description, attributes,
                       (embedding IS NOT NULL) AS has_embedding
                FROM product_models
                ORDER BY model_group_id;
                """
            )
            models = cur.fetchall()
            cur.execute(
                """
                SELECT product_id, model_group_id, color, price, currency,
                       availability, sizes, images
                FROM product_variants
                ORDER BY model_group_id, product_id;
                """
            )
            variants_raw = cur.fetchall()

    variants_by_model: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for v in variants_raw:
        sizes = _parse_json_obj(v.get("sizes"), [])
        images = _parse_json_obj(v.get("images"), [])
        variants_by_model[str(v["model_group_id"])].append({
            "product_id": str(v["product_id"]),
            "color": (v.get("color") or "").strip(),
            "price": float(v["price"]) if v.get("price") is not None else None,
            "currency": (v.get("currency") or "TRY").strip(),
            "availability": (v.get("availability") or "").strip(),
            "sizes": [str(s) for s in sizes] if isinstance(sizes, list) else [],
            "images": [str(u) for u in images] if isinstance(images, list) else [],
        })

    rows: list[dict[str, Any]] = []
    for m in models:
        mgid = str(m["model_group_id"])
        rep_id = str(m.get("representative_product_id") or mgid)
        vars_list = variants_by_model.get(mgid, [])
        colors_list: list[str] = []
        seen_colors: set[str] = set()
        prices: list[float] = []
        all_ids: set[str] = {mgid, rep_id}
        images_list: list[str] = []
        currency = "TRY"

        for v in vars_list:
            all_ids.add(v["product_id"])
            if v["color"] and v["color"] not in seen_colors:
                seen_colors.add(v["color"])
                colors_list.append(v["color"])
            if v["price"] is not None:
                prices.append(v["price"])
            if v["currency"]:
                currency = v["currency"]
            if not images_list and v["images"]:
                images_list = v["images"]

        attrs_dict = _parse_json_obj(m.get("attributes"), {})
        if not isinstance(attrs_dict, dict):
            attrs_dict = {}

        rows.append({
            "model_group_id": mgid,
            "product_id": rep_id,
            "name": (m.get("name") or "").strip(),
            "brand": (m.get("brand") or "").strip(),
            "gender": (m.get("gender") or "").strip(),
            "category_path": (m.get("category_path") or "").strip(),
            "fabric": (m.get("fabric") or "").strip(),
            "description": (m.get("description") or "").strip(),
            "attrs_dict": attrs_dict,
            "variants": vars_list,
            "colors_list": colors_list,
            "color": ", ".join(colors_list),
            "price": min(prices) if prices else None,
            "currency": currency,
            "images_list": images_list,
            "variant_count": len(vars_list),
            "has_embedding": bool(m.get("has_embedding")),
            "all_ids": all_ids,
        })

    return pd.DataFrame(rows)


def _candidate_urls(api_url: str) -> list[str]:
    clean = api_url.rstrip("/")
    urls = [clean]
    if "://localhost" in clean:
        urls.append(clean.replace("://localhost", "://127.0.0.1", 1))
    return urls


def get_retrieval_info(api_url: str) -> tuple[dict[str, Any] | None, str | None]:
    last_error = "Bilinmeyen bağlantı hatası"
    for base_url in _candidate_urls(api_url):
        try:
            with httpx.Client(timeout=5.0, trust_env=False) as client:
                resp = client.get(f"{base_url}/info")
                if resp.status_code == 404:
                    resp = client.get(f"{base_url}/health")
                resp.raise_for_status()
                payload = resp.json() if resp.content else {"status": "ok"}
                if not isinstance(payload, dict):
                    payload = {"status": "ok"}
                payload["resolved_url"] = base_url
                return payload, None
        except httpx.HTTPStatusError as exc:
            last_error = f"HTTP {exc.response.status_code} ({base_url})"
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc} ({base_url})"
    return None, last_error


def embed_query(api_url: str, query: str) -> tuple[list[float], float]:
    t0 = time.perf_counter()
    last_exc: Exception | None = None
    vectors: Any = None
    for base_url in _candidate_urls(api_url):
        try:
            with httpx.Client(timeout=30.0, trust_env=False) as client:
                resp = client.post(
                    f"{base_url}/embed",
                    json={"inputs": query, "normalize": True},
                )
                resp.raise_for_status()
                vectors = resp.json()
                last_exc = None
                break
        except httpx.ConnectError as exc:
            last_exc = exc
    if last_exc is not None:
        raise last_exc
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    if not vectors or not isinstance(vectors[0], list):
        raise ValueError("Retrieval.API /embed beklenmeyen yanıt döndürdü.")
    return vectors[0], elapsed_ms


def rerank_docs(api_url: str, query: str, docs: list[str]) -> tuple[list[dict[str, Any]], float]:
    if not docs:
        return [], 0.0
    t0 = time.perf_counter()
    last_exc: Exception | None = None
    ranked: Any = None
    for base_url in _candidate_urls(api_url):
        try:
            with httpx.Client(timeout=120.0, trust_env=False) as client:
                resp = client.post(
                    f"{base_url}/rerank",
                    json={"query": query, "texts": docs, "truncate": True},
                )
                resp.raise_for_status()
                ranked = resp.json()
                last_exc = None
                break
        except httpx.ConnectError as exc:
            last_exc = exc
    if last_exc is not None:
        raise last_exc
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return ranked, elapsed_ms


def build_reranker_text(row: dict[str, Any] | pd.Series) -> str:
    """Mirror Catalog.Application ProductTextBuilder.BuildRerankerText verbatim."""
    colors_list = row.get("colors_list") or []
    colors = ", ".join(c for c in colors_list if str(c).strip())
    attrs_dict = row.get("attrs_dict") or {}
    attrs = ", ".join(
        f"{k}: {v}"
        for k, v in attrs_dict.items()
        if v is not None and str(v).strip()
    )
    base_text = (
        f"{row.get('name') or ''} | "
        f"Kategori: {row.get('category_path') or ''} | "
        f"Kumaş: {row.get('fabric') or ''} | "
        f"Özellikler: {attrs} | "
        f"Açıklama: {row.get('description') or ''}"
    )
    return f"{colors} | {base_text}" if colors else base_text


def is_kids_row(row: dict[str, Any] | pd.Series) -> bool:
    gender = _tr_lower(str(row.get("gender") or ""))
    cat = _tr_lower(str(row.get("category_path") or ""))
    return any(marker in gender or marker in cat for marker in _KIDS_MARKERS)


def search_vector_candidates(
    db_cfg: dict[str, Any],
    query_vec: list[float],
    top_k: int = 200,
    *,
    gender: str | None = None,
    category: str | None = None,
    colors: list[str] | None = None,
    size: str | None = None,
    min_price: float | None = None,
    max_price: float | None = None,
) -> tuple[list[tuple[str, float]], float]:
    """Mirror ProductRepository.SearchVectorCandidatesAsync with direct SQL filters and LIMIT."""
    vec_literal = "[" + ",".join(f"{x:.8g}" for x in query_vec) + "]"
    filter_where, filter_params = _build_filter_sql(gender, category, colors, size, min_price, max_price)
    where_parts = ["pm.embedding IS NOT NULL", *filter_where]

    sql = f"""
        SELECT pm.model_group_id,
               1 - (pm.embedding <=> %s::vector) AS similarity
        FROM product_models pm
        WHERE {' AND '.join(where_parts)}
        ORDER BY pm.embedding <=> %s::vector
        LIMIT %s;
    """
    params = [vec_literal, *filter_params, vec_literal, top_k]
    conn_kwargs = {**db_cfg, "connect_timeout": int(db_cfg.get("connect_timeout", 5))}

    ef_search = max(40, min(1000, max(int(top_k), 100)))
    t0 = time.perf_counter()
    ranked: list[tuple[str, float]] = []
    with psycopg2.connect(**conn_kwargs) as conn:
        with conn.cursor() as cur:
            cur.execute(f"SET LOCAL hnsw.ef_search = {ef_search};")
            try:
                cur.execute("SAVEPOINT sp_hnsw_iter;")
                cur.execute("SET LOCAL hnsw.iterative_scan = relaxed_order;")
                cur.execute("RELEASE SAVEPOINT sp_hnsw_iter;")
            except psycopg2.Error:
                cur.execute("ROLLBACK TO SAVEPOINT sp_hnsw_iter;")
                cur.execute("RELEASE SAVEPOINT sp_hnsw_iter;")
            cur.execute(sql, params)
            for mgid, sim in cur.fetchall():
                ranked.append((str(mgid), float(sim) if sim is not None else 0.0))
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return ranked, elapsed_ms


def search_fts_candidates(
    db_cfg: dict[str, Any],
    query: str,
    top_k: int = 200,
    *,
    fts_mode: str = "or_weighted",
    use_indexed_tsv: bool = True,
    gender: str | None = None,
    category: str | None = None,
    colors: list[str] | None = None,
    size: str | None = None,
    min_price: float | None = None,
    max_price: float | None = None,
) -> tuple[list[tuple[str, float]], float]:
    """Run live PostgreSQL Turkish FTS with direct SQL filters (indexed search_tsv or fallback)."""
    if not query.strip():
        return [], 0.0

    q = query.strip()
    where_parts, filter_params = _build_filter_sql(gender, category, colors, size, min_price, max_price)
    sql = _build_fts_sql(where_parts, fts_mode=fts_mode, use_indexed_tsv=use_indexed_tsv)
    if fts_mode == "strict_and":
        params: list[Any] = [q, *filter_params, top_k]
    else:
        params = [q, q, *filter_params, top_k]

    conn_kwargs = {**db_cfg, "connect_timeout": int(db_cfg.get("connect_timeout", 5))}
    t0 = time.perf_counter()
    ranked: list[tuple[str, float]] = []
    with psycopg2.connect(**conn_kwargs) as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            for mgid, score in cur.fetchall():
                ranked.append((str(mgid), float(score) if score is not None else 0.0))
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return ranked, elapsed_ms


def resolve_rsf_alpha(search_mode: str = "balanced") -> float:
    return RSF_MODE_ALPHAS.get((search_mode or "balanced").strip().lower(), RSF_MODE_ALPHAS["balanced"])


def _normalize_minmax_clamped(ranked: list[tuple[str, float]]) -> dict[str, float]:
    """Mirror Catalog.Application SearchProductsQueryHandler.NormalizeMinMax."""
    if not ranked:
        return {}
    vals = [float(s) for _, s in ranked]
    lo, hi = min(vals), max(vals)
    span = hi - lo
    out: dict[str, float] = {}
    for mgid, raw_s in ranked:
        s = float(raw_s)
        norm = max(0.0, min(1.0, s)) if span <= 1e-12 else (s - lo) / span
        if mgid not in out or norm > out[mgid]:
            out[mgid] = norm
    return out


def fuse_candidates(
    df_by_id: dict[str, dict[str, Any]],
    vector_ranked: list[tuple[str, float]],
    fts_ranked: list[tuple[str, float]],
    *,
    method: str = "RSF",
    search_mode: str = "balanced",
    filter_kids: bool = False,
) -> pd.DataFrame:
    """Fuse pgvector and PostgreSQL FTS rankings identically to production Min-Max RSF."""
    if not vector_ranked and not fts_ranked:
        return pd.DataFrame()

    if filter_kids:
        vector_ranked = [(m, s) for m, s in vector_ranked if m in df_by_id and not is_kids_row(df_by_id[m])]
        fts_ranked = [(m, s) for m, s in fts_ranked if m in df_by_id and not is_kids_row(df_by_id[m])]

    vec_rank_map = {m: i + 1 for i, (m, _) in enumerate(vector_ranked)}
    vec_sim_map = {m: s for m, s in vector_ranked}
    fts_rank_map = {m: i + 1 for i, (m, _) in enumerate(fts_ranked)}
    fts_score_map = {m: s for m, s in fts_ranked}

    candidate_ids = [m for m in (set(vec_rank_map) | set(fts_rank_map)) if m in df_by_id]
    if not candidate_ids:
        return pd.DataFrame()

    vec_norm = _normalize_minmax_clamped(vector_ranked)
    fts_norm_map = _normalize_minmax_clamped(fts_ranked)
    alpha = resolve_rsf_alpha(search_mode)
    w_kw = 1.0 - alpha

    rows: list[dict[str, Any]] = []
    for mgid in candidate_ids:
        base = df_by_id[mgid]
        emb_sim = vec_sim_map.get(mgid, 0.0)
        rank_emb = vec_rank_map.get(mgid)
        fts_raw = fts_score_map.get(mgid, 0.0)
        fts_n = fts_norm_map.get(mgid, 0.0)
        rank_fts = fts_rank_map.get(mgid)

        if method == "Vector":
            score = emb_sim if rank_emb is not None else -1.0
        elif method == "FTS":
            score = fts_raw if rank_fts is not None else -1.0
        else:  # Min-Max RSF
            score = alpha * vec_norm.get(mgid, 0.0) + w_kw * fts_n

        rows.append({
            **base,
            "final_score": float(score),
            "emb_sim": float(emb_sim) if rank_emb is not None else np.nan,
            "rank_emb": rank_emb,
            "fts_score": float(fts_raw),
            "fts_norm": float(fts_n),
            "rank_fts": rank_fts,
            "rerank_score": np.nan,
        })

    out = pd.DataFrame(rows).sort_values(["final_score", "model_group_id"], ascending=[False, True]).reset_index(drop=True)
    out["rank_stage1"] = np.arange(1, len(out) + 1)
    out["rank_final"] = out["rank_stage1"]
    return out


def apply_live_reranker(
    res_df: pd.DataFrame,
    retrieval_url: str,
    query: str,
    top_n: int = 32,
) -> tuple[pd.DataFrame, float]:
    """Rerank Top-N rows using live Retrieval.API /rerank."""
    if res_df.empty or top_n <= 0:
        return res_df, 0.0

    head = res_df.head(top_n).copy().reset_index(drop=True)
    tail = res_df.iloc[top_n:].copy()
    docs = [build_reranker_text(r) for _, r in head.iterrows()]
    ranked, elapsed_ms = rerank_docs(retrieval_url, query, docs)

    score_map = {int(item["index"]): float(item["score"]) for item in ranked if "index" in item}
    head["rerank_score"] = [score_map.get(i, np.nan) for i in range(len(head))]
    head = head.sort_values("rerank_score", ascending=False, na_position="last").reset_index(drop=True)

    combined = pd.concat([head, tail], ignore_index=True)
    combined["rank_final"] = np.arange(1, len(combined) + 1)
    return combined, elapsed_ms


def run_live_search(
    df_by_id: dict[str, dict[str, Any]],
    db_cfg: dict[str, Any],
    retrieval_url: str,
    query: str,
    *,
    search_mode: str = "balanced",
    stage1_pool: int = 200,
    use_reranker: bool = True,
    rerank_top_n: int = 32,
    filter_kids: bool = False,
    gender: str | None = None,
    category: str | None = None,
    colors: list[str] | None = None,
    size: str | None = None,
    min_price: float | None = None,
    max_price: float | None = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    q_vec, embed_ms = embed_query(retrieval_url, query)
    has_tsv, _ = check_search_tsv_ready(db_cfg)
    filter_kwargs = dict(
        gender=gender,
        category=category,
        colors=colors,
        size=size,
        min_price=min_price,
        max_price=max_price,
    )
    vector_ranked, vector_ms = search_vector_candidates(
        db_cfg,
        q_vec,
        top_k=stage1_pool,
        **filter_kwargs,
    )
    fts_ranked, fts_ms = search_fts_candidates(
        db_cfg,
        query,
        top_k=stage1_pool,
        fts_mode="or_weighted",
        use_indexed_tsv=has_tsv,
        **filter_kwargs,
    )
    res_df = fuse_candidates(
        df_by_id,
        vector_ranked,
        fts_ranked,
        method="RSF",
        search_mode=search_mode,
        filter_kids=filter_kids,
    )
    rerank_ms = 0.0
    if use_reranker and not res_df.empty:
        res_df, rerank_ms = apply_live_reranker(res_df, retrieval_url, query, top_n=rerank_top_n)

    alpha = resolve_rsf_alpha(search_mode)
    stats = {
        "embed_ms": round(embed_ms, 1),
        "vector_ms": round(vector_ms, 1),
        "fts_ms": round(fts_ms, 1),
        "rerank_ms": round(rerank_ms, 1),
        "total_ms": round(embed_ms + vector_ms + fts_ms + rerank_ms, 1),
        "vector_count": len(vector_ranked),
        "fts_count": len(fts_ranked),
        "indexed_tsv": has_tsv,
        "alpha": alpha,
        "search_mode": search_mode,
    }
    return res_df, stats


def build_labeling_pool(
    df_by_id: dict[str, dict[str, Any]],
    db_cfg: dict[str, Any],
    retrieval_url: str,
    query_item: dict[str, Any],
    *,
    per_source_k: int = 12,
    use_reranker: bool = True,
    rerank_top_n: int = 32,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Build an ordered deduplicated candidate pool from RSF+Reranker, pgvector, and PG FTS."""
    query = str(query_item["query"]).strip()
    filter_kids = bool(query_item.get("filter_kids", False))
    filter_kwargs = dict(
        gender=query_item.get("gender"),
        category=query_item.get("category"),
        colors=query_item.get("colors"),
        size=query_item.get("size"),
        min_price=query_item.get("min_price"),
        max_price=query_item.get("max_price"),
    )

    q_vec, embed_ms = embed_query(retrieval_url, query)
    has_tsv, _ = check_search_tsv_ready(db_cfg)
    vector_ranked, vector_ms = search_vector_candidates(db_cfg, q_vec, top_k=200, **filter_kwargs)
    fts_ranked, fts_ms = search_fts_candidates(
        db_cfg,
        query,
        top_k=200,
        fts_mode="or_weighted",
        use_indexed_tsv=has_tsv,
        **filter_kwargs,
    )

    vec_df = fuse_candidates(df_by_id, vector_ranked, [], method="Vector", filter_kids=filter_kids)
    fts_df = fuse_candidates(df_by_id, [], fts_ranked, method="FTS", filter_kids=filter_kids)
    rsf_df = fuse_candidates(df_by_id, vector_ranked, fts_ranked, method="RSF", search_mode="balanced", filter_kids=filter_kids)

    rerank_ms = 0.0
    if use_reranker and not rsf_df.empty:
        rsf_df, rerank_ms = apply_live_reranker(rsf_df, retrieval_url, query, top_n=rerank_top_n)

    pool_ids: list[str] = []
    seen: set[str] = set()
    for src_df in (rsf_df, vec_df, fts_df):
        if src_df.empty:
            continue
        for mgid in src_df.head(per_source_k)["model_group_id"].tolist():
            if mgid not in seen and mgid in df_by_id:
                seen.add(mgid)
                pool_ids.append(mgid)

    pool_df = pd.DataFrame([df_by_id[m] for m in pool_ids]) if pool_ids else pd.DataFrame()
    stats = {
        "pool_size": len(pool_ids),
        "vector_count": len(vector_ranked),
        "fts_count": len(fts_ranked),
        "embed_ms": round(embed_ms, 1),
        "vector_ms": round(vector_ms, 1),
        "fts_ms": round(fts_ms, 1),
        "rerank_ms": round(rerank_ms, 1),
        "indexed_tsv": has_tsv,
    }
    return pool_df, stats


def _tokenize_tr(text: str) -> list[str]:
    return _TOKEN_RE.findall(_tr_lower(text or ""))


def _row_bm25_text(row: dict[str, Any]) -> str:
    """Mirror search_tsv field weights (name=3x, category+fabric=2x, attrs+description=1x)."""
    name = str(row.get("name") or "")
    cat = str(row.get("category_path") or "")
    fabric = str(row.get("fabric") or "")
    desc = str(row.get("description") or "")
    attrs_dict = row.get("attrs_dict") or {}
    attrs = " ".join(str(v) for v in attrs_dict.values() if v is not None and str(v).strip())
    return " ".join([name, name, name, cat, cat, fabric, fabric, attrs, desc])


def _row_matches_filters(
    row: dict[str, Any],
    *,
    gender: str | None = None,
    category: str | None = None,
    colors: list[str] | None = None,
    size: str | None = None,
    min_price: float | None = None,
    max_price: float | None = None,
) -> bool:
    """Mirror ProductRepository SQL filter semantics in Python for fair BM25Okapi comparison."""
    if gender and gender.strip():
        if _tr_lower(str(row.get("gender") or "")) != _tr_lower(gender.strip()):
            return False
    if category and category.strip():
        if _tr_lower(category.strip()) not in _tr_lower(str(row.get("category_path") or "")):
            return False

    clean_colors = [_tr_lower(c.strip()) for c in (colors or []) if c and c.strip()]
    clean_size = size.strip().lower() if (size and size.strip()) else None
    has_min = min_price is not None and min_price > 0
    has_max = max_price is not None and max_price > 0

    if not (clean_colors or clean_size or has_min or has_max):
        return True

    for var in row.get("variants") or []:
        if clean_colors:
            vcol = _tr_lower(str(var.get("color") or ""))
            if not any(c in vcol for c in clean_colors):
                continue
        if clean_size:
            vsizes = {str(s).lower() for s in (var.get("sizes") or [])}
            if clean_size not in vsizes:
                continue
        vprice = var.get("price")
        if has_min and (vprice is None or float(vprice) < float(min_price)):
            continue
        if has_max and (vprice is None or float(vprice) > float(max_price)):
            continue
        return True
    return False


def build_bm25_index(df_by_id: dict[str, dict[str, Any]]) -> tuple[list[str], BM25Okapi]:
    """Build an in-memory Turkish BM25Okapi index over the live PostgreSQL catalog models."""
    ids = list(df_by_id.keys())
    corpus = [_tokenize_tr(_row_bm25_text(df_by_id[m])) for m in ids]
    return ids, BM25Okapi(corpus)


def search_bm25_candidates(
    bm25_bundle: tuple[list[str], BM25Okapi],
    df_by_id: dict[str, dict[str, Any]],
    query: str,
    top_k: int = 200,
    *,
    gender: str | None = None,
    category: str | None = None,
    colors: list[str] | None = None,
    size: str | None = None,
    min_price: float | None = None,
    max_price: float | None = None,
) -> tuple[list[tuple[str, float]], float]:
    """Run BM25Okapi with exact SQL-equivalent filters for Stage-1 comparison against PG FTS."""
    tokens = _tokenize_tr(query)
    if not tokens:
        return [], 0.0
    ids, bm25 = bm25_bundle
    t0 = time.perf_counter()
    scores = bm25.get_scores(tokens)
    scored: list[tuple[str, float]] = []
    for mgid, sc in zip(ids, scores):
        f_sc = float(sc)
        if f_sc <= 0.0:
            continue
        if _row_matches_filters(
            df_by_id[mgid],
            gender=gender,
            category=category,
            colors=colors,
            size=size,
            min_price=min_price,
            max_price=max_price,
        ):
            scored.append((mgid, f_sc))
    scored.sort(key=lambda pair: pair[1], reverse=True)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return scored[:top_k], elapsed_ms


def compute_stage1_cache_key(golden: list[dict[str, Any]], stage1_pool: int, db_cfg: dict[str, Any]) -> str:
    payload = {
        "pool": int(stage1_pool),
        "db": f"{db_cfg.get('host')}:{db_cfg.get('port')}/{db_cfg.get('dbname')}",
        "golden": [
            {
                "q": str(g.get("query") or "").strip(),
                "b": g.get("bucket") or "genel",
                "e": sorted(str(x) for x in g.get("expected_ids", [])),
                "g": g.get("gender"),
                "c": g.get("category"),
                "col": sorted(g.get("colors") or []),
                "s": g.get("size"),
                "min": g.get("min_price"),
                "max": g.get("max_price"),
                "nk": bool(g.get("filter_kids", False)),
            }
            for g in golden
        ],
    }
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def save_precomputed_cache(cache_key: str, records: list[dict[str, Any]], path: Path = STAGE1_CACHE_PATH) -> None:
    path.write_text(json.dumps({"key": cache_key, "records": records}, ensure_ascii=False), encoding="utf-8")


def load_precomputed_cache(cache_key: str, path: Path = STAGE1_CACHE_PATH) -> list[dict[str, Any]] | None:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("key") == cache_key and isinstance(data.get("records"), list):
            records = data["records"]
            for rec in records:
                for list_key in ("vector_ranked", "fts_or", "fts_and", "bm25"):
                    if isinstance(rec.get(list_key), list):
                        rec[list_key] = [(str(item[0]), float(item[1])) for item in rec[list_key]]
            return records
    except (OSError, json.JSONDecodeError):
        return None
    return None


def _drop_kids(ranked: list[tuple[str, float]], df_by_id: dict[str, dict[str, Any]], filter_kids: bool) -> list[tuple[str, float]]:
    if not filter_kids:
        return ranked
    return [(m, float(s)) for m, s in ranked if m in df_by_id and not is_kids_row(df_by_id[m])]


def precompute_golden_stage1(
    golden: list[dict[str, Any]],
    df_by_id: dict[str, dict[str, Any]],
    db_cfg: dict[str, Any],
    retrieval_url: str,
    *,
    stage1_pool: int = 200,
) -> list[dict[str, Any]]:
    """Run Embed + pgvector + PG FTS (OR & AND) + BM25Okapi once per golden query."""
    has_tsv, _ = check_search_tsv_ready(db_cfg)
    bm25_bundle = build_bm25_index(df_by_id)
    records: list[dict[str, Any]] = []
    for g in golden:
        query = str(g["query"]).strip()
        filter_kids = bool(g.get("filter_kids", False))
        q_vec, embed_ms = embed_query(retrieval_url, query)
        filter_kwargs = dict(
            gender=g.get("gender"),
            category=g.get("category"),
            colors=g.get("colors"),
            size=g.get("size"),
            min_price=g.get("min_price"),
            max_price=g.get("max_price"),
        )
        vector_ranked, vector_ms = search_vector_candidates(db_cfg, q_vec, top_k=stage1_pool, **filter_kwargs)
        fts_or, fts_or_ms = search_fts_candidates(
            db_cfg, query, top_k=stage1_pool, fts_mode="or_weighted", use_indexed_tsv=has_tsv, **filter_kwargs
        )
        fts_and, fts_and_ms = search_fts_candidates(
            db_cfg, query, top_k=stage1_pool, fts_mode="strict_and", use_indexed_tsv=False, **filter_kwargs
        )
        bm25_ranked, bm25_ms = search_bm25_candidates(bm25_bundle, df_by_id, query, top_k=stage1_pool, **filter_kwargs)

        records.append({
            "query": query,
            "bucket": g.get("bucket") or "genel",
            "expected_ids": [str(x) for x in g.get("expected_ids", [])],
            "search_mode": g.get("search_mode"),
            "filter_kids": filter_kids,
            "vector_ranked": _drop_kids(vector_ranked, df_by_id, filter_kids),
            "fts_or": _drop_kids(fts_or, df_by_id, filter_kids),
            "fts_and": _drop_kids(fts_and, df_by_id, filter_kids),
            "bm25": _drop_kids(bm25_ranked, df_by_id, filter_kids),
            "embed_ms": embed_ms,
            "vector_ms": vector_ms,
            "fts_or_ms": fts_or_ms,
            "fts_and_ms": fts_and_ms,
            "bm25_ms": bm25_ms,
        })
    return records


