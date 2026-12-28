"""PostgreSQL + pgvector idempotent schema management, UPSERT, browsing, and stats."""

from __future__ import annotations

import csv
import html
import json
import re
import unicodedata
from pathlib import Path
from typing import Any

import psycopg2
from psycopg2.extras import execute_batch, execute_values

from app.color_normalizer import resolve_color
from app.config import (
    DEFAULT_EMBEDDINGS_CSV,
    DEFAULT_MODELS_CSV,
    DEFAULT_VARIANTS_CSV,
    settings,
)
from app.text_builder import build_embedding_text, compute_content_hash

csv.field_size_limit(10 * 1024 * 1024)


def get_db_connection() -> psycopg2.extensions.connection:
    """Open a new psycopg2 connection using settings.db_config."""
    return psycopg2.connect(**settings.db_config)


def _slugify_tr(text: str) -> str:
    tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
    ascii_text = unicodedata.normalize("NFKD", text.translate(tr_map)).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")


def _load_embeddings_map(embeddings_csv: Path | None) -> dict[str, tuple[str, str]]:
    if embeddings_csv is None or not embeddings_csv.exists():
        return {}
    result: dict[str, tuple[str, str]] = {}
    with embeddings_csv.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            mgid = (row.get("model_group_id") or "").strip()
            c_hash = (row.get("content_hash") or "").strip()
            vec = (row.get("embedding") or "").strip()
            if mgid and c_hash and vec:
                result[mgid] = (c_hash, vec)
    return result


def ensure_schema(conn: psycopg2.extensions.connection) -> None:
    """Create pgvector extension and tables matching Catalog.API CatalogDbContext.cs."""
    with conn.cursor() as cur:
        cur.execute("CREATE EXTENSION IF NOT EXISTS vector;")
        cur.execute("""
            CREATE TABLE IF NOT EXISTS categories (
                id         SERIAL PRIMARY KEY,
                name       VARCHAR(128) NOT NULL,
                slug       VARCHAR(160) NOT NULL,
                parent_id  INT REFERENCES categories(id) ON DELETE CASCADE,
                level      SMALLINT NOT NULL,
                full_path  TEXT NOT NULL UNIQUE,
                is_leaf    BOOLEAN NOT NULL DEFAULT FALSE,
                created_at TIMESTAMPTZ DEFAULT NOW()
            );
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS product_models (
                model_group_id            VARCHAR(32) PRIMARY KEY,
                representative_product_id VARCHAR(32),
                category_id               INT REFERENCES categories(id),
                name                      TEXT NOT NULL,
                brand                     VARCHAR(128),
                gender                    VARCHAR(32),
                category_path             TEXT,
                description               TEXT,
                fabric                    TEXT,
                attributes                JSONB,
                content_hash              VARCHAR(40) NOT NULL,
                embedding                 vector(768),
                created_at                TIMESTAMPTZ DEFAULT NOW(),
                updated_at                TIMESTAMPTZ DEFAULT NOW()
            );
        """)
        cur.execute("ALTER TABLE product_models ADD COLUMN IF NOT EXISTS category_id INT REFERENCES categories(id);")
        cur.execute("""
            CREATE TABLE IF NOT EXISTS product_variants (
                product_id     VARCHAR(32) PRIMARY KEY,
                model_group_id VARCHAR(32) NOT NULL REFERENCES product_models(model_group_id) ON DELETE CASCADE,
                sku            VARCHAR(64),
                color          VARCHAR(64),
                price          DECIMAL(10, 2),
                currency       VARCHAR(10),
                availability   VARCHAR(32),
                sizes          JSONB,
                images         JSONB,
                product_url    TEXT,
                updated_at     TIMESTAMPTZ DEFAULT NOW()
            );
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_categories_parent ON categories(parent_id);")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_product_models_category_id ON product_models(category_id);")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_product_variants_model ON product_variants(model_group_id);")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_product_variants_color ON product_variants(color);")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_product_models_category ON product_models(category_path);")
        cur.execute("ALTER TABLE product_models ADD COLUMN IF NOT EXISTS search_tsv tsvector;")
        cur.execute("""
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
        """)
        cur.execute("DROP TRIGGER IF EXISTS trg_product_models_search_tsv ON product_models;")
        cur.execute("""
            CREATE TRIGGER trg_product_models_search_tsv
                BEFORE INSERT OR UPDATE OF name, category_path, fabric, attributes, description
                ON product_models
                FOR EACH ROW
                EXECUTE FUNCTION product_models_search_tsv_trigger();
        """)
        cur.execute("""
            UPDATE product_models
            SET search_tsv =
                setweight(to_tsvector('turkish', COALESCE(name, '')), 'A') ||
                setweight(to_tsvector('turkish', COALESCE(category_path, '') || ' ' || COALESCE(fabric, '')), 'B') ||
                setweight(jsonb_to_tsvector('turkish', COALESCE(attributes, '{}'::jsonb), '["string"]'), 'C') ||
                setweight(to_tsvector('turkish', COALESCE(description, '')), 'D')
            WHERE search_tsv IS NULL;
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_product_models_search_tsv ON product_models USING GIN (search_tsv);")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_product_models_gender ON product_models(gender);")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_product_variants_price ON product_variants(price);")
    conn.commit()


def fetch_existing_product_ids() -> set[str]:
    """Return all product_id values currently stored in product_variants."""
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('public.product_variants');")
            if cur.fetchone()[0] is None:
                return set()
            cur.execute("SELECT product_id FROM product_variants;")
            return {str(row[0]) for row in cur.fetchall() if row[0]}
    finally:
        conn.close()


def sync_categories_taxonomy(conn: psycopg2.extensions.connection) -> int:
    """Build a 3-level category tree from product_models.category_path and link category_id."""
    path_to_id: dict[str, int] = {}
    updates: list[tuple[int, str, str]] = []

    with conn.cursor() as cur:
        cur.execute("SELECT model_group_id, category_path FROM product_models WHERE category_path IS NOT NULL;")
        rows = cur.fetchall()

        for mgid, raw_path in rows:
            parts = [html.unescape(p.strip()) for p in (raw_path or "").split(">") if p.strip()][:3]
            if not parts:
                continue

            parent_id: int | None = None
            leaf_id: int | None = None
            for idx, name in enumerate(parts, start=1):
                full_path = " > ".join(parts[:idx])
                if full_path not in path_to_id:
                    is_leaf = idx == len(parts)
                    cur.execute(
                        """
                        INSERT INTO categories (name, slug, parent_id, level, full_path, is_leaf)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        ON CONFLICT (full_path) DO UPDATE SET
                            name = EXCLUDED.name,
                            slug = EXCLUDED.slug,
                            parent_id = EXCLUDED.parent_id,
                            level = EXCLUDED.level,
                            is_leaf = EXCLUDED.is_leaf
                        RETURNING id;
                        """,
                        (name, _slugify_tr(name), parent_id, idx, full_path, is_leaf),
                    )
                    path_to_id[full_path] = int(cur.fetchone()[0])

                parent_id = path_to_id[full_path]
                leaf_id = parent_id

            if leaf_id is not None:
                updates.append((leaf_id, " > ".join(parts), mgid))

        if updates:
            execute_batch(
                cur,
                "UPDATE product_models SET category_id = %s, category_path = %s WHERE model_group_id = %s;",
                updates,
                page_size=500,
            )

    conn.commit()
    return len(path_to_id)


def _parse_jsonb(raw: str, default: Any) -> str:
    if not raw:
        return json.dumps(default, ensure_ascii=False)
    try:
        json.loads(raw)
        return raw
    except json.JSONDecodeError:
        return json.dumps(default, ensure_ascii=False)


def _parse_decimal(raw: Any) -> float | None:
    if raw is None or raw == "":
        return None
    try:
        return float(raw)
    except (ValueError, TypeError):
        return None


def update_database(
    models_csv: Path = DEFAULT_MODELS_CSV,
    variants_csv: Path = DEFAULT_VARIANTS_CSV,
    embeddings_csv: Path | None = DEFAULT_EMBEDDINGS_CSV,
) -> dict[str, int]:
    """Read scraped CSV files (plus optional precomputed embeddings CSV) and UPSERT into PostgreSQL."""
    if not models_csv.exists() or not variants_csv.exists():
        raise FileNotFoundError(f"CSV file not found: {models_csv} / {variants_csv}")

    with models_csv.open("r", encoding="utf-8", newline="") as f:
        model_rows = list(csv.DictReader(f))
    with variants_csv.open("r", encoding="utf-8", newline="") as f:
        variant_rows = list(csv.DictReader(f))

    embeddings_map = _load_embeddings_map(embeddings_csv)

    conn = get_db_connection()
    try:
        ensure_schema(conn)

        model_tuples = []
        embeddings_applied = 0
        for r in model_rows:
            mgid = r["model_group_id"]
            emb_text = build_embedding_text(r)
            c_hash = compute_content_hash(emb_text)
            cached = embeddings_map.get(mgid)
            emb_vec: str | None = None
            if cached is not None and cached[0] == c_hash:
                emb_vec = cached[1]
                embeddings_applied += 1

            model_tuples.append((
                mgid,
                r.get("representative_product_id", ""),
                r.get("name", ""),
                r.get("brand", ""),
                r.get("gender", ""),
                r.get("category_path", ""),
                r.get("description", ""),
                r.get("fabric", ""),
                _parse_jsonb(r.get("attributes", ""), {}),
                c_hash,
                emb_vec,
            ))

        variant_tuples = []
        for r in variant_rows:
            product_url = r.get("product_url", "")
            clean_color = resolve_color(r.get("color"), product_url)
            variant_tuples.append((
                r["product_id"],
                r["model_group_id"],
                r.get("sku", ""),
                clean_color,
                _parse_decimal(r.get("price")),
                r.get("currency", "TRY"),
                r.get("availability", ""),
                _parse_jsonb(r.get("sizes", ""), []),
                _parse_jsonb(r.get("images", ""), []),
                product_url,
            ))

        with conn.cursor() as cur:
            if model_tuples:
                execute_values(
                    cur,
                    """
                    INSERT INTO product_models (
                        model_group_id, representative_product_id, name, brand, gender,
                        category_path, description, fabric, attributes, content_hash, embedding
                    )
                    VALUES %s
                    ON CONFLICT (model_group_id) DO UPDATE SET
                        representative_product_id = EXCLUDED.representative_product_id,
                        name = EXCLUDED.name,
                        brand = EXCLUDED.brand,
                        gender = EXCLUDED.gender,
                        category_path = EXCLUDED.category_path,
                        description = EXCLUDED.description,
                        fabric = EXCLUDED.fabric,
                        attributes = EXCLUDED.attributes,
                        embedding = CASE
                            WHEN EXCLUDED.embedding IS NOT NULL THEN EXCLUDED.embedding
                            WHEN product_models.content_hash IS DISTINCT FROM EXCLUDED.content_hash THEN NULL
                            ELSE product_models.embedding
                        END,
                        content_hash = EXCLUDED.content_hash,
                        updated_at = NOW();
                    """,
                    model_tuples,
                    template="(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::vector)",
                    page_size=250,
                )

            if variant_tuples:
                execute_values(
                    cur,
                    """
                    INSERT INTO product_variants (
                        product_id, model_group_id, sku, color, price,
                        currency, availability, sizes, images, product_url
                    )
                    VALUES %s
                    ON CONFLICT (product_id) DO UPDATE SET
                        model_group_id = EXCLUDED.model_group_id,
                        sku = EXCLUDED.sku,
                        color = EXCLUDED.color,
                        price = EXCLUDED.price,
                        currency = EXCLUDED.currency,
                        availability = EXCLUDED.availability,
                        sizes = EXCLUDED.sizes,
                        images = EXCLUDED.images,
                        product_url = EXCLUDED.product_url,
                        updated_at = NOW();
                    """,
                    variant_tuples,
                    page_size=500,
                )

            if embeddings_applied > 0:
                cur.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_product_models_embedding
                    ON product_models USING hnsw (embedding vector_cosine_ops);
                    """
                )

            cur.execute("SELECT COUNT(*) FROM product_models WHERE embedding IS NULL;")
            pending_embeddings = int(cur.fetchone()[0])

        conn.commit()
        categories_synced = sync_categories_taxonomy(conn)
    finally:
        conn.close()

    return {
        "models_upserted": len(model_tuples),
        "variants_upserted": len(variant_tuples),
        "embeddings_applied": embeddings_applied,
        "categories_synced": categories_synced,
        "pending_embeddings": pending_embeddings,
    }


def get_db_stats() -> dict[str, Any]:
    """Query live PostgreSQL catalog counts, embedding coverage, and top categories."""
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*), COUNT(embedding) FROM product_models;")
            total_models, embedded_models = (int(x) for x in cur.fetchone())

            cur.execute(
                "SELECT COUNT(*), COUNT(DISTINCT color) FROM product_variants "
                "WHERE color IS NOT NULL AND color <> '';"
            )
            colored_variants, distinct_colors = (int(x) for x in cur.fetchone())

            cur.execute("SELECT COUNT(*) FROM product_variants;")
            total_variants = int(cur.fetchone()[0])

            cur.execute("""
                SELECT COALESCE(NULLIF(pm.gender, ''), 'Unknown'),
                       COUNT(DISTINCT pm.model_group_id),
                       COUNT(pv.product_id)
                FROM product_models pm
                LEFT JOIN product_variants pv ON pv.model_group_id = pm.model_group_id
                GROUP BY 1
                ORDER BY 2 DESC;
            """)
            gender_variants = [(str(r[0]), int(r[1]), int(r[2])) for r in cur.fetchall()]
            genders = [(g, m) for g, m, _ in gender_variants]

            cur.execute("""
                SELECT COALESCE(NULLIF(pm.category_path, ''), 'Unknown'),
                       COALESCE(NULLIF(pm.gender, ''), 'Unknown'),
                       COUNT(DISTINCT pm.model_group_id),
                       COUNT(pv.product_id)
                FROM product_models pm
                LEFT JOIN product_variants pv ON pv.model_group_id = pm.model_group_id
                GROUP BY 1, 2
                ORDER BY 3 DESC, 4 DESC;
            """)
            all_categories = [(str(r[0]), str(r[1]), int(r[2]), int(r[3])) for r in cur.fetchall()]
            top_categories = [(cat, m) for cat, _, m, _ in all_categories[:10]]

            cur.execute("""
                SELECT COALESCE(NULLIF(color, ''), 'Bilinmeyen'), COUNT(*)
                FROM product_variants
                GROUP BY 1
                ORDER BY 2 DESC;
            """)
            colors_dist = [(str(r[0]), int(r[1])) for r in cur.fetchall()]

        return {
            "total_models": total_models,
            "embedded_models": embedded_models,
            "pending_embeddings": total_models - embedded_models,
            "total_variants": total_variants,
            "colored_variants": colored_variants,
            "distinct_colors": distinct_colors,
            "genders": genders,
            "gender_variants": gender_variants,
            "top_categories": top_categories,
            "all_categories": all_categories,
            "colors_dist": colors_dist,
        }
    finally:
        conn.close()


def query_db_products(
    search: str = "",
    gender: str = "",
    color: str = "",
    category: str = "",
    embedding_filter: str = "all",
    page: int = 1,
    page_size: int = 25,
) -> dict[str, Any]:
    """Query paginated PostgreSQL models with variant summary and filter options."""
    page = max(1, page)
    page_size = max(1, min(page_size, 200))
    offset = (page - 1) * page_size

    where_clauses: list[str] = []
    params: list[Any] = []

    if search.strip():
        like = f"%{search.strip()}%"
        where_clauses.append(
            "(pm.name ILIKE %s OR pm.model_group_id ILIKE %s OR pm.representative_product_id ILIKE %s "
            "OR pm.category_path ILIKE %s)"
        )
        params.extend([like, like, like, like])

    if gender.strip():
        where_clauses.append("pm.gender = %s")
        params.append(gender.strip())

    if category.strip():
        where_clauses.append("pm.category_path ILIKE %s")
        params.append(f"%{category.strip()}%")

    if color.strip():
        where_clauses.append(
            "EXISTS (SELECT 1 FROM product_variants pv WHERE pv.model_group_id = pm.model_group_id AND pv.color = %s)"
        )
        params.append(color.strip())

    if embedding_filter == "embedded":
        where_clauses.append("pm.embedding IS NOT NULL")
    elif embedding_filter == "missing":
        where_clauses.append("pm.embedding IS NULL")

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) FROM product_models pm {where_sql};", params)
            total = int(cur.fetchone()[0])

            cur.execute(
                f"""
                SELECT
                    pm.model_group_id,
                    pm.representative_product_id,
                    pm.name,
                    pm.brand,
                    pm.gender,
                    pm.category_path,
                    (pm.embedding IS NOT NULL) AS has_embedding,
                    COUNT(pv.product_id) AS variant_count,
                    COALESCE(array_agg(DISTINCT pv.color) FILTER (WHERE pv.color IS NOT NULL AND pv.color <> ''), ARRAY[]::text[]) AS colors,
                    MIN(pv.price) AS min_price,
                    MAX(pv.price) AS max_price,
                    (
                        SELECT pv2.images->>0
                        FROM product_variants pv2
                        WHERE pv2.model_group_id = pm.model_group_id
                          AND jsonb_typeof(pv2.images) = 'array'
                          AND jsonb_array_length(pv2.images) > 0
                        ORDER BY (pv2.product_id = pm.representative_product_id) DESC, pv2.product_id
                        LIMIT 1
                    ) AS image_url
                FROM product_models pm
                LEFT JOIN product_variants pv ON pv.model_group_id = pm.model_group_id
                {where_sql}
                GROUP BY pm.model_group_id
                ORDER BY pm.updated_at DESC, pm.name ASC
                LIMIT %s OFFSET %s;
                """,
                [*params, page_size, offset],
            )
            items = [
                {
                    "image_url": row[11] or "",
                    "representative_product_id": row[1] or "",
                    "model_group_id": row[0],
                    "name": row[2],
                    "brand": row[3] or "",
                    "gender": row[4] or "",
                    "category_path": row[5] or "",
                    "colors": ", ".join(sorted(row[8] or [])),
                    "min_price": float(row[9]) if row[9] is not None else None,
                    "max_price": float(row[10]) if row[10] is not None else None,
                    "variant_count": int(row[7] or 0),
                    "has_embedding": bool(row[6]),
                }
                for row in cur.fetchall()
            ]

            cur.execute("SELECT DISTINCT gender FROM product_models WHERE gender IS NOT NULL AND gender <> '' ORDER BY 1;")
            genders = [str(r[0]) for r in cur.fetchall()]
            cur.execute("SELECT DISTINCT color FROM product_variants WHERE color IS NOT NULL AND color <> '' ORDER BY 1;")
            colors = [str(r[0]) for r in cur.fetchall()]
            cur.execute("SELECT DISTINCT category_path FROM product_models WHERE category_path IS NOT NULL AND category_path <> '' ORDER BY 1;")
            categories = [str(r[0]) for r in cur.fetchall()]

        return {
            "total": total,
            "items": items,
            "genders": genders,
            "colors": colors,
            "categories": categories,
        }
    finally:
        conn.close()
