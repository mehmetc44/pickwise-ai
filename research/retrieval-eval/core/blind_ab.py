"""Blind A/B preference testing for Stage-1 and Stage-2 hybrid search methods."""

from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from core.db_search import (
    build_reranker_text,
    check_search_tsv_ready,
    embed_query,
    is_kids_row,
    rerank_docs,
    search_fts_candidates,
    search_vector_candidates,
)
from core.fusion import rank_by_method
from core.metrics import BUCKET_ORDER
from core.rerank_eval import apply_cached_rerank

EVAL_ROOT = Path(__file__).resolve().parents[1]
BLIND_AB_VOTES_PATH = EVAL_ROOT / "results" / "blind_ab_votes.json"

AB_PAIR_PRESETS: dict[str, dict[str, Any]] = {
    "rrf_vs_rsf_rerank": {
        "title": "Weighted RRF + Reranker vs Min-Max RSF + Reranker",
        "a_spec_key": "rrf",
        "a_use_rerank": True,
        "a_id": "rrf+rerank",
        "a_label": "Weighted RRF + Reranker",
        "b_spec_key": "rsf",
        "b_use_rerank": True,
        "b_id": "rsf+rerank",
        "b_label": "Min-Max RSF + Reranker",
        "uses_reranker": True,
    },
    "rrf_vs_rsf_stage1": {
        "title": "Weighted RRF vs Min-Max RSF (Reranker Yok)",
        "a_spec_key": "rrf",
        "a_use_rerank": False,
        "a_id": "rrf",
        "a_label": "Weighted RRF (Reranker Yok)",
        "b_spec_key": "rsf",
        "b_use_rerank": False,
        "b_id": "rsf",
        "b_label": "Min-Max RSF (Reranker Yok)",
        "uses_reranker": False,
    },
    "rsf_rerank_vs_stage1": {
        "title": "Min-Max RSF + Reranker vs Min-Max RSF (Reranker Yok)",
        "a_spec_key": "rsf",
        "a_use_rerank": True,
        "a_id": "rsf+rerank",
        "a_label": "Min-Max RSF + Reranker",
        "b_spec_key": "rsf",
        "b_use_rerank": False,
        "b_id": "rsf",
        "b_label": "Min-Max RSF (Reranker Yok)",
        "uses_reranker": True,
    },
}


def assign_blind_sides(
    query: str,
    pair_key: str,
    method_a_id: str,
    method_b_id: str,
    seed: int = 42,
) -> tuple[str, str]:
    """Deterministically coin-flip left/right placement to prevent position bias."""
    payload = f"{seed}|{pair_key}|{str(query).strip()}".encode("utf-8")
    digest = hashlib.sha256(payload).digest()
    if digest[0] % 2 == 0:
        return method_a_id, method_b_id
    return method_b_id, method_a_id


def _make_item_id(pair_key: str, eff_top_n: int, query: str, is_live: bool = False) -> str:
    tag = "live" if is_live else "cached"
    digest = hashlib.sha256(f"{tag}|{pair_key}|{eff_top_n}|{query}".encode("utf-8")).hexdigest()[:10]
    return f"{tag}_{digest}"


def build_ab_items(
    records: list[dict[str, Any]],
    stage1_rankings: dict[str, list[list[str]]],
    rerank_cache: dict[str, Any],
    *,
    pair_key: str = "rrf_vs_rsf_rerank",
    top_n: int = 32,
    only_different: bool = True,
    seed: int = 42,
) -> list[dict[str, Any]]:
    """Build blind A/B comparison items from cached Stage-1 & Stage-2 scores."""
    if pair_key not in AB_PAIR_PRESETS:
        raise ValueError(f"Bilinmeyen A/B çifti: {pair_key}")
    preset = AB_PAIR_PRESETS[pair_key]
    eff_top_n = int(top_n) if preset["uses_reranker"] else 0
    scores_map: dict[str, dict[str, float]] = (rerank_cache or {}).get("scores") or {}

    a_lists = stage1_rankings[preset["a_spec_key"]]
    b_lists = stage1_rankings[preset["b_spec_key"]]
    a_id, b_id = preset["a_id"], preset["b_id"]

    items: list[dict[str, Any]] = []
    for i, rec in enumerate(records):
        query = str(rec["query"]).strip()
        bucket = str(rec.get("bucket") or "genel")
        q_scores = scores_map.get(query) or {}

        ranked_a = apply_cached_rerank(a_lists[i], q_scores, eff_top_n) if preset["a_use_rerank"] else a_lists[i]
        ranked_b = apply_cached_rerank(b_lists[i], q_scores, eff_top_n) if preset["b_use_rerank"] else b_lists[i]

        top5_a = [str(x) for x in ranked_a[:5]]
        top5_b = [str(x) for x in ranked_b[:5]]
        is_different = top5_a != top5_b
        if only_different and not is_different:
            continue

        set_a, set_b = set(top5_a), set(top5_b)
        overlap = len(set_a & set_b)
        diff_items = len(set_a - set_b)

        left_method, right_method = assign_blind_sides(query, pair_key, a_id, b_id, seed=seed)
        if left_method == a_id:
            left_top5, right_top5 = top5_a, top5_b
        else:
            left_top5, right_top5 = top5_b, top5_a

        items.append({
            "item_id": _make_item_id(pair_key, eff_top_n, query, is_live=False),
            "query": query,
            "bucket": bucket,
            "pair_key": pair_key,
            "top_n": eff_top_n,
            "left_method": left_method,
            "right_method": right_method,
            "left_top5": left_top5,
            "right_top5": right_top5,
            "overlap": overlap,
            "diff_items": diff_items,
            "is_different": is_different,
            "is_live": False,
        })

    items.sort(key=lambda it: (it["overlap"], it["bucket"], it["query"]))
    return items


def run_live_ab_query(
    query: str,
    df_by_id: dict[str, dict[str, Any]],
    db_cfg: dict[str, Any],
    retrieval_url: str,
    stage1_specs: list[dict[str, Any]],
    *,
    pair_key: str = "rrf_vs_rsf_rerank",
    top_n: int = 32,
    gender: str | None = None,
    category: str | None = None,
    filter_kids: bool = False,
    seed: int = 42,
) -> dict[str, Any]:
    """Run an unseen live query through both preset methods and return a blinded A/B item."""
    if pair_key not in AB_PAIR_PRESETS:
        raise ValueError(f"Bilinmeyen A/B çifti: {pair_key}")
    clean_q = str(query).strip()
    if not clean_q:
        raise ValueError("Sorgu boş olamaz.")

    preset = AB_PAIR_PRESETS[pair_key]
    eff_top_n = int(top_n) if preset["uses_reranker"] else 0
    spec_by_key = {s["key"]: s for s in stage1_specs}
    spec_a = spec_by_key[preset["a_spec_key"]]
    spec_b = spec_by_key[preset["b_spec_key"]]

    q_vec, _ = embed_query(retrieval_url, clean_q)
    has_tsv, _ = check_search_tsv_ready(db_cfg)
    filter_kwargs = dict(gender=gender, category=category)
    vec_ranked, _ = search_vector_candidates(db_cfg, q_vec, top_k=200, **filter_kwargs)
    fts_ranked, _ = search_fts_candidates(
        db_cfg,
        clean_q,
        top_k=200,
        fts_mode="or_weighted",
        use_indexed_tsv=has_tsv,
        **filter_kwargs,
    )

    if filter_kids:
        vec_ranked = [(m, s) for m, s in vec_ranked if m in df_by_id and not is_kids_row(df_by_id[m])]
        fts_ranked = [(m, s) for m, s in fts_ranked if m in df_by_id and not is_kids_row(df_by_id[m])]

    ranked_a = rank_by_method(spec_a["method"], vec_ranked, fts_ranked, spec_a.get("params"))
    ranked_b = rank_by_method(spec_b["method"], vec_ranked, fts_ranked, spec_b.get("params"))

    q_scores: dict[str, float] = {}
    if preset["uses_reranker"]:
        seen: set[str] = set()
        union_ids: list[str] = []
        if preset["a_use_rerank"]:
            for mgid in ranked_a[:eff_top_n]:
                if mgid not in seen and mgid in df_by_id:
                    seen.add(mgid)
                    union_ids.append(mgid)
        if preset["b_use_rerank"]:
            for mgid in ranked_b[:eff_top_n]:
                if mgid not in seen and mgid in df_by_id:
                    seen.add(mgid)
                    union_ids.append(mgid)

        for start in range(0, len(union_ids), 32):
            batch_ids = union_ids[start : start + 32]
            docs = [build_reranker_text(df_by_id[m]) for m in batch_ids]
            ranked_rr, _ = rerank_docs(retrieval_url, clean_q, docs)
            for item in ranked_rr:
                idx = item.get("index")
                sc = item.get("score")
                if idx is not None and sc is not None and 0 <= int(idx) < len(batch_ids):
                    q_scores[batch_ids[int(idx)]] = float(sc)

    if preset["a_use_rerank"]:
        ranked_a = apply_cached_rerank(ranked_a, q_scores, eff_top_n)
    if preset["b_use_rerank"]:
        ranked_b = apply_cached_rerank(ranked_b, q_scores, eff_top_n)

    top5_a = [str(x) for x in ranked_a[:5]]
    top5_b = [str(x) for x in ranked_b[:5]]
    set_a, set_b = set(top5_a), set(top5_b)
    overlap = len(set_a & set_b)
    diff_items = len(set_a - set_b)

    a_id, b_id = preset["a_id"], preset["b_id"]
    left_method, right_method = assign_blind_sides(clean_q, pair_key, a_id, b_id, seed=seed)
    if left_method == a_id:
        left_top5, right_top5 = top5_a, top5_b
    else:
        left_top5, right_top5 = top5_b, top5_a

    return {
        "item_id": _make_item_id(pair_key, eff_top_n, clean_q, is_live=True),
        "query": clean_q,
        "bucket": "canlı",
        "pair_key": pair_key,
        "top_n": eff_top_n,
        "left_method": left_method,
        "right_method": right_method,
        "left_top5": left_top5,
        "right_top5": right_top5,
        "overlap": overlap,
        "diff_items": diff_items,
        "is_different": top5_a != top5_b,
        "is_live": True,
    }


def load_ab_votes(path: Path = BLIND_AB_VOTES_PATH) -> list[dict[str, Any]]:
    """Load saved blind A/B votes from JSON, returning empty list if missing/corrupt."""
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            return [v for v in raw if isinstance(v, dict)]
    except (OSError, json.JSONDecodeError):
        return []
    return []


def _write_votes(votes: list[dict[str, Any]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(votes, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_path.replace(path)


def save_ab_vote(
    item: dict[str, Any],
    choice: str,
    path: Path = BLIND_AB_VOTES_PATH,
) -> dict[str, Any]:
    """Save or overwrite a blind A/B vote for (pair_key, top_n, query)."""
    if choice not in ("left", "right", "tie"):
        raise ValueError(f"Geçersiz oy: {choice}")

    if choice == "left":
        winner_method = item["left_method"]
    elif choice == "right":
        winner_method = item["right_method"]
    else:
        winner_method = "tie"

    vote = {
        "voted_at": datetime.now(timezone.utc).isoformat(),
        "pair_key": item["pair_key"],
        "top_n": int(item["top_n"]),
        "query": str(item["query"]).strip(),
        "bucket": str(item.get("bucket") or "genel"),
        "is_live": bool(item.get("is_live", False)),
        "left_method": item["left_method"],
        "right_method": item["right_method"],
        "choice": choice,
        "winner_method": winner_method,
    }

    existing = load_ab_votes(path)
    filtered = [
        v
        for v in existing
        if not (
            v.get("pair_key") == vote["pair_key"]
            and int(v.get("top_n", 0)) == vote["top_n"]
            and str(v.get("query", "")).strip() == vote["query"]
        )
    ]
    filtered.append(vote)
    _write_votes(filtered, path)
    return vote


def clear_ab_votes(
    pair_key: str | None = None,
    top_n: int | None = None,
    path: Path = BLIND_AB_VOTES_PATH,
) -> None:
    """Clear all blind A/B votes or only those matching (pair_key, top_n)."""
    if pair_key is None:
        if path.exists():
            path.unlink()
        return
    existing = load_ab_votes(path)
    kept = [
        v
        for v in existing
        if not (
            v.get("pair_key") == pair_key
            and (top_n is None or int(v.get("top_n", 0)) == int(top_n))
        )
    ]
    _write_votes(kept, path)


def exact_sign_test_pvalue(wins_a: int, wins_b: int) -> float:
    """Exact two-sided binomial sign test p-value (H0: p = 0.5)."""
    a = int(wins_a)
    b = int(wins_b)
    n = a + b
    if n <= 0:
        return 1.0
    m = min(a, b)
    tail = sum(math.comb(n, k) for k in range(0, m + 1)) / (2 ** n)
    return min(1.0, 2.0 * tail)


def summarize_ab_votes(
    votes: list[dict[str, Any]],
    *,
    pair_key: str,
    top_n: int,
) -> dict[str, Any]:
    """Aggregate revealed blind A/B votes with per-bucket breakdown and sign-test p-value."""
    preset = AB_PAIR_PRESETS[pair_key]
    eff_top_n = int(top_n) if preset["uses_reranker"] else 0
    a_id, a_label = preset["a_id"], preset["a_label"]
    b_id, b_label = preset["b_id"], preset["b_label"]
    id_to_label = {a_id: a_label, b_id: b_label, "tie": "Eşit"}

    scoped = [
        v
        for v in votes
        if v.get("pair_key") == pair_key and int(v.get("top_n", 0)) == eff_top_n
    ]

    wins_a = sum(1 for v in scoped if v.get("winner_method") == a_id)
    wins_b = sum(1 for v in scoped if v.get("winner_method") == b_id)
    ties = sum(1 for v in scoped if v.get("winner_method") == "tie")
    decisive = wins_a + wins_b
    p_value = exact_sign_test_pvalue(wins_a, wins_b)

    if wins_a > wins_b:
        winner_label = a_label
    elif wins_b > wins_a:
        winner_label = b_label
    else:
        winner_label = "Berabere"

    by_bucket: dict[str, dict[str, int]] = defaultdict(lambda: {"a": 0, "b": 0, "tie": 0})
    revealed_rows: list[dict[str, Any]] = []
    for v in scoped:
        bkt = str(v.get("bucket") or "genel")
        w = v.get("winner_method")
        if w == a_id:
            by_bucket[bkt]["a"] += 1
        elif w == b_id:
            by_bucket[bkt]["b"] += 1
        else:
            by_bucket[bkt]["tie"] += 1
        revealed_rows.append({
            "Kova": bkt,
            "Sorgu": v.get("query", ""),
            "Sol (Liste A)": id_to_label.get(v.get("left_method", ""), v.get("left_method", "")),
            "Sağ (Liste B)": id_to_label.get(v.get("right_method", ""), v.get("right_method", "")),
            "Kazanan": id_to_label.get(w, str(w)),
        })

    bucket_order = (*BUCKET_ORDER, "canlı")
    bucket_rows: list[dict[str, Any]] = []
    for bkt in bucket_order:
        if bkt not in by_bucket:
            continue
        cnt = by_bucket[bkt]
        bucket_rows.append({
            "Kova": bkt,
            "Oy": cnt["a"] + cnt["b"] + cnt["tie"],
            a_label: cnt["a"],
            b_label: cnt["b"],
            "Eşit": cnt["tie"],
        })

    return {
        "total": len(scoped),
        "wins_a": wins_a,
        "wins_b": wins_b,
        "ties": ties,
        "decisive": decisive,
        "win_rate_a": round((wins_a / decisive) * 100.0, 1) if decisive > 0 else 0.0,
        "win_rate_b": round((wins_b / decisive) * 100.0, 1) if decisive > 0 else 0.0,
        "p_value": round(p_value, 4),
        "a_id": a_id,
        "b_id": b_id,
        "a_label": a_label,
        "b_label": b_label,
        "winner_label": winner_label,
        "bucket_df": pd.DataFrame(bucket_rows),
        "revealed_df": pd.DataFrame(revealed_rows),
    }

