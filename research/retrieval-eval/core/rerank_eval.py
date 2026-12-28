"""Stage-2 Cross-Encoder Reranker evaluation with pointwise disk caching & JSON result export."""

from __future__ import annotations

import copy
import json
import math
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd

from core.db_search import build_reranker_text, rerank_docs
from core.fusion import format_params, rank_by_method
from core.metrics import BUCKET_ORDER, METRIC_KEYS, aggregate_metrics, compute_ranked_metrics

EVAL_ROOT = Path(__file__).resolve().parents[1]
RERANK_CACHE_PATH = EVAL_ROOT / ".cache_rerank_scores.json"
RESULTS_DIR = EVAL_ROOT / "results"
STAGE1_RESULTS_PATH = RESULTS_DIR / "stage1_results.json"
STAGE2_RESULTS_PATH = RESULTS_DIR / "stage2_rerank_results.json"

DEFAULT_STAGE1_SPECS: list[dict[str, Any]] = [
    {
        "key": "rrf",
        "label": "Weighted RRF",
        "method": "rrf",
        "lexical_key": "fts_or",
        "params": {"w_vec": 0.50, "k": 15},
    },
    {
        "key": "rsf",
        "label": "Min-Max RSF",
        "method": "rsf",
        "lexical_key": "fts_or",
        "params": {"alpha": 0.55},
    },
    {
        "key": "combmnz",
        "label": "CombMNZ",
        "method": "combmnz",
        "lexical_key": "fts_or",
        "params": {"alpha": 0.55, "gamma": 0.10},
    },
    {
        "key": "dbsf",
        "label": "DBSF (3σ)",
        "method": "dbsf",
        "lexical_key": "fts_or",
        "params": {"alpha": 0.70},
    },
]


def build_stage1_specs(cv_results: dict[Any, Any] | None = None) -> list[dict[str, Any]]:
    """Return Stage-1 PG FTS (OR+GIN) specs, overriding params from 5-Fold CV results if available."""
    specs = copy.deepcopy(DEFAULT_STAGE1_SPECS)
    if cv_results:
        for spec in specs:
            cv_entry = cv_results.get((spec["method"], spec["lexical_key"]))
            if isinstance(cv_entry, dict) and isinstance(cv_entry.get("best_params"), dict):
                spec["params"] = dict(cv_entry["best_params"])
    return specs


def _empty_cache() -> dict[str, Any]:
    return {
        "meta": {
            "total_scored_pairs": 0,
            "total_ms": 0.0,
            "ms_per_doc": 0.0,
        },
        "scores": {},
    }


def load_rerank_cache(path: Path = RERANK_CACHE_PATH) -> dict[str, Any]:
    """Load pointwise reranker scores cache from disk, returning empty cache if missing/corrupt."""
    if not path.exists():
        return _empty_cache()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return _empty_cache()
        meta_raw = raw.get("meta") if isinstance(raw.get("meta"), dict) else {}
        total_pairs = int(meta_raw.get("total_scored_pairs", 0) or 0)
        total_ms = float(meta_raw.get("total_ms", 0.0) or 0.0)
        ms_per_doc = float(meta_raw.get("ms_per_doc", (total_ms / total_pairs) if total_pairs > 0 else 0.0) or 0.0)
        scores_raw = raw.get("scores") if isinstance(raw.get("scores"), dict) else {}
        scores: dict[str, dict[str, float]] = {}
        for q, q_map in scores_raw.items():
            if not isinstance(q_map, dict):
                continue
            cleaned: dict[str, float] = {}
            for mgid, val in q_map.items():
                try:
                    fval = float(val)
                    if math.isfinite(fval):
                        cleaned[str(mgid)] = fval
                except (TypeError, ValueError):
                    continue
            if cleaned:
                scores[str(q)] = cleaned
        return {
            "meta": {
                "total_scored_pairs": total_pairs,
                "total_ms": total_ms,
                "ms_per_doc": ms_per_doc,
            },
            "scores": scores,
        }
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return _empty_cache()


def save_rerank_cache(cache: dict[str, Any], path: Path = RERANK_CACHE_PATH) -> None:
    """Persist pointwise reranker scores cache to disk as UTF-8 JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    tmp_path.replace(path)


def clear_rerank_cache(path: Path = RERANK_CACHE_PATH) -> None:
    """Delete the pointwise reranker scores cache file if it exists."""
    if path.exists():
        path.unlink()


def _json_clean(value: Any) -> Any:
    """Recursively convert numpy scalars, NaN/Inf floats, and DataFrames to JSON-safe values."""
    if isinstance(value, pd.DataFrame):
        return _json_clean(value.to_dict(orient="records"))
    if isinstance(value, dict):
        return {str(k): _json_clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_clean(v) for v in value]
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating, float)):
        f = float(value)
        return None if (math.isnan(f) or math.isinf(f)) else f
    if isinstance(value, (np.bool_,)):
        return bool(value)
    return value


def save_stage1_results_json(
    comp: dict[str, Any],
    *,
    n_queries: int,
    stage1_pool: int,
    path: Path = STAGE1_RESULTS_PATH,
) -> Path:
    """Export Stage-1 final comparison results to structured UTF-8 JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    cv_best_params: dict[str, Any] = {}
    cv_folds: dict[str, Any] = {}
    for key, res in (comp.get("cv_results") or {}).items():
        if isinstance(key, tuple) and len(key) == 2:
            str_key = f"{key[0]}__{key[1]}"
        else:
            str_key = str(key)
        cv_best_params[str_key] = _json_clean(res.get("best_params", {}))
        fold_df = res.get("fold_df")
        if isinstance(fold_df, pd.DataFrame):
            cv_folds[str_key] = _json_clean(fold_df)

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "n_queries": int(n_queries),
        "stage1_pool": int(stage1_pool),
        "leaderboard": _json_clean(comp.get("leaderboard_df", pd.DataFrame())),
        "bucket_matrix": _json_clean(comp.get("bucket_matrix_df", pd.DataFrame())),
        "cv_best_params": cv_best_params,
        "cv_folds": cv_folds,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def save_stage2_results_json(
    eval_res: dict[str, Any],
    pareto_df: pd.DataFrame,
    *,
    n_queries: int,
    top_n: int,
    max_top_n: int,
    ms_per_doc: float,
    path: Path = STAGE2_RESULTS_PATH,
) -> Path:
    """Export Stage-2 Reranker evaluation results to structured UTF-8 JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "n_queries": int(n_queries),
        "top_n": int(top_n),
        "max_top_n": int(max_top_n),
        "ms_per_doc": _json_clean(round(float(ms_per_doc), 3)),
        "leaderboard": _json_clean(eval_res.get("leaderboard_df", pd.DataFrame())),
        "bucket_matrix": _json_clean(eval_res.get("bucket_df", pd.DataFrame())),
        "top_n_pareto": _json_clean(pareto_df),
        "per_query_by_label": _json_clean(eval_res.get("per_query_by_label", {})),
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def collect_stage1_rankings(
    records: list[dict[str, Any]],
    stage1_specs: list[dict[str, Any]],
) -> dict[str, list[list[str]]]:
    """Compute ranked model_group_id lists for every Stage-1 spec and query."""
    rankings: dict[str, list[list[str]]] = {}
    for spec in stage1_specs:
        method = spec["method"]
        lex_key = spec["lexical_key"]
        params = spec.get("params")
        rankings[spec["key"]] = [
            rank_by_method(method, rec.get("vector_ranked", []), rec.get(lex_key, []), params)
            for rec in records
        ]
    return rankings


def compute_missing_candidates(
    records: list[dict[str, Any]],
    stage1_rankings: dict[str, list[list[str]]],
    cache: dict[str, Any],
    max_top_n: int,
) -> tuple[list[tuple[int, str, list[str]]], int, int]:
    """Return (missing_per_query, total_unique_pairs, already_cached_pairs) across spec union."""
    scores_map: dict[str, dict[str, float]] = cache.get("scores") or {}
    missing_per_query: list[tuple[int, str, list[str]]] = []
    total_unique = 0
    already_cached = 0

    for i, rec in enumerate(records):
        query = str(rec["query"]).strip()
        seen: set[str] = set()
        union_ids: list[str] = []
        for ranked_list in stage1_rankings.values():
            if i >= len(ranked_list):
                continue
            for mgid in ranked_list[i][:max_top_n]:
                sm = str(mgid)
                if sm not in seen:
                    seen.add(sm)
                    union_ids.append(sm)

        q_cached = scores_map.get(query) or {}
        missing_ids: list[str] = []
        for mgid in union_ids:
            total_unique += 1
            if mgid in q_cached:
                already_cached += 1
            else:
                missing_ids.append(mgid)

        if missing_ids:
            missing_per_query.append((i, query, missing_ids))

    return missing_per_query, total_unique, already_cached


def score_missing_candidates(
    records: list[dict[str, Any]],
    df_by_id: dict[str, dict[str, Any]],
    retrieval_url: str,
    stage1_rankings: dict[str, list[list[str]]],
    cache: dict[str, Any],
    *,
    max_top_n: int = 32,
    chunk_size: int = 32,
    cache_path: Path = RERANK_CACHE_PATH,
    rerank_fn: Callable[[str, str, list[str]], tuple[list[dict[str, Any]], float]] = rerank_docs,
    progress_cb: Callable[[int, int, str, int, float], None] | None = None,
) -> dict[str, Any]:
    """Incrementally score missing union candidates in chunks and persist cache after each query."""
    effective_chunk = max(1, min(int(chunk_size), 32))
    missing_per_query, total_unique, already_cached = compute_missing_candidates(
        records, stage1_rankings, cache, max_top_n
    )

    meta = cache.setdefault("meta", {"total_scored_pairs": 0, "total_ms": 0.0, "ms_per_doc": 0.0})
    scores = cache.setdefault("scores", {})

    newly_scored = 0
    total_missing_queries = len(missing_per_query)

    for q_done, (_, query, missing_ids) in enumerate(missing_per_query, 1):
        valid_ids = [mgid for mgid in missing_ids if mgid in df_by_id]
        q_elapsed_ms = 0.0
        q_scored_count = 0

        for start in range(0, len(valid_ids), effective_chunk):
            batch_ids = valid_ids[start : start + effective_chunk]
            docs = [build_reranker_text(df_by_id[mgid]) for mgid in batch_ids]
            ranked, elapsed_ms = rerank_fn(retrieval_url, query, docs)
            q_elapsed_ms += float(elapsed_ms)

            q_scores = scores.setdefault(query, {})
            for item in ranked:
                if "index" not in item or "score" not in item:
                    continue
                idx = int(item["index"])
                if 0 <= idx < len(batch_ids):
                    q_scores[batch_ids[idx]] = float(item["score"])
                    q_scored_count += 1

        if q_scored_count > 0:
            newly_scored += q_scored_count
            meta["total_scored_pairs"] = int(meta.get("total_scored_pairs", 0)) + q_scored_count
            meta["total_ms"] = float(meta.get("total_ms", 0.0)) + q_elapsed_ms
            if meta["total_scored_pairs"] > 0:
                meta["ms_per_doc"] = meta["total_ms"] / meta["total_scored_pairs"]
            save_rerank_cache(cache, cache_path)

        if progress_cb is not None:
            progress_cb(q_done, total_missing_queries, query, len(valid_ids), q_elapsed_ms)

    return {
        "total_unique_pairs": total_unique,
        "already_cached_pairs": already_cached,
        "newly_scored_pairs": newly_scored,
        "total_cached_now": already_cached + newly_scored,
        "ms_per_doc": float(meta.get("ms_per_doc", 0.0)),
    }


def apply_cached_rerank(
    ranked_ids: list[str],
    query_scores: dict[str, float],
    top_n: int,
) -> list[str]:
    """Reorder head[:top_n] by descending cached reranker score, preserving Stage-1 order on ties/tail."""
    if top_n <= 0 or not ranked_ids:
        return list(ranked_ids)
    head = ranked_ids[:top_n]
    tail = ranked_ids[top_n:]
    scored_head = sorted(
        enumerate(head),
        key=lambda pair: (-float(query_scores.get(pair[1], float("-inf"))), pair[0]),
    )
    return [mgid for _, mgid in scored_head] + list(tail)


def _avg_stage1_latency_ms(records: list[dict[str, Any]]) -> float:
    if not records:
        return 0.0
    totals = [
        float(rec.get("embed_ms", 0.0))
        + float(rec.get("vector_ms", 0.0))
        + float(rec.get("fts_or_ms", 0.0))
        for rec in records
    ]
    return float(np.mean(totals))


def evaluate_stage2_configs(
    records: list[dict[str, Any]],
    model_all_ids: dict[str, set[str]],
    stage1_specs: list[dict[str, Any]],
    stage1_rankings: dict[str, list[list[str]]],
    cache: dict[str, Any],
    *,
    top_n: int = 32,
) -> dict[str, Any]:
    """Evaluate every Stage-1 spec both without Reranker and with cached Cross-Encoder Reranker."""
    avg_s1_ms = _avg_stage1_latency_ms(records)
    ms_per_doc = float((cache.get("meta") or {}).get("ms_per_doc", 0.0))
    scores_map: dict[str, dict[str, float]] = cache.get("scores") or {}

    leaderboard_rows: list[dict[str, Any]] = []
    bucket_rows: list[dict[str, Any]] = []
    per_query_by_label: dict[str, list[dict[str, Any]]] = {}
    spec_pairs: dict[str, tuple[str, str]] = {}

    for spec in stage1_specs:
        skey = spec["key"]
        base_label = spec["label"]
        param_str = format_params(spec.get("params"))
        ranked_lists = stage1_rankings[skey]

        s1_label = f"{base_label} (Reranker Yok)"
        rr_label = f"{base_label} + Reranker (Top-{top_n})"
        spec_pairs[skey] = (s1_label, rr_label)

        s1_summary_ref: dict[str, float] | None = None
        for use_rr, label in ((False, s1_label), (True, rr_label)):
            pq_metrics: list[dict[str, Any]] = []
            pq_rows: list[dict[str, Any]] = []
            bucket_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)

            for i, rec in enumerate(records):
                query = str(rec["query"]).strip()
                bucket = str(rec.get("bucket") or "genel")
                expected = {str(x) for x in rec["expected_ids"]}
                base_ranked = ranked_lists[i]
                final_ranked = (
                    apply_cached_rerank(base_ranked, scores_map.get(query) or {}, top_n)
                    if use_rr
                    else base_ranked
                )
                m = compute_ranked_metrics(final_ranked, model_all_ids, expected)
                pq_metrics.append(m)
                bucket_groups[bucket].append(m)
                pq_rows.append({
                    "Kova": bucket,
                    "Sorgu": query,
                    "Beklenen": len(expected),
                    "Final #": m["first_rank"],
                    "Precision@5": round(float(m["Precision@5"]), 3),
                    "NDCG@5": round(float(m["NDCG@5"]), 3),
                    "Hit@5": round(float(m["Hit@5"]), 3),
                    "Recall@5": round(float(m["Recall@5"]), 3),
                    "Recall@20": round(float(m["Recall@20"]), 3),
                })

            summary = aggregate_metrics(pq_metrics)
            if not use_rr:
                s1_summary_ref = summary
                d_p5 = 0.0
                d_ndcg5 = 0.0
                est_ms = round(avg_s1_ms, 1)
                rr_tag = "Kapalı"
            else:
                ref = s1_summary_ref or summary
                d_p5 = round(summary["Precision@5"] - ref["Precision@5"], 4)
                d_ndcg5 = round(summary["NDCG@5"] - ref["NDCG@5"], 4)
                est_ms = round(avg_s1_ms + ms_per_doc * top_n, 1)
                rr_tag = f"Top-{top_n}"

            leaderboard_rows.append({
                "Yöntem": label,
                "Baz Yöntem": base_label,
                "Parametre": param_str,
                "Reranker": rr_tag,
                **{k: summary[k] for k in (*METRIC_KEYS, "Stage1_Obj")},
                "Δ P@5": d_p5,
                "Δ NDCG@5": d_ndcg5,
                "Tahmini Süre (ms)": est_ms,
            })
            per_query_by_label[label] = pq_rows

            for bucket in BUCKET_ORDER:
                items = bucket_groups.get(bucket)
                if not items:
                    continue
                b_agg = aggregate_metrics(items)
                bucket_rows.append({
                    "Yöntem": label,
                    "Baz Yöntem": base_label,
                    "Reranker": rr_tag,
                    "Kova": bucket,
                    "Sorgu": len(items),
                    "Precision@5": b_agg["Precision@5"],
                    "NDCG@5": b_agg["NDCG@5"],
                    "Hit@5": b_agg["Hit@5"],
                    "Hit@1": b_agg["Hit@1"],
                    "MRR@5": b_agg["MRR@5"],
                    "Recall@5": b_agg["Recall@5"],
                    "Recall@20": b_agg["Recall@20"],
                    "Recall@50": b_agg["Recall@50"],
                })

    leaderboard_df = (
        pd.DataFrame(leaderboard_rows)
        .sort_values(["NDCG@5", "Precision@5", "MRR@5", "Hit@5"], ascending=False)
        .reset_index(drop=True)
    )
    bucket_df = pd.DataFrame(bucket_rows)
    return {
        "leaderboard_df": leaderboard_df,
        "bucket_df": bucket_df,
        "per_query_by_label": per_query_by_label,
        "spec_pairs": spec_pairs,
        "avg_stage1_ms": round(avg_s1_ms, 1),
        "ms_per_doc": round(ms_per_doc, 3),
    }


def sweep_rerank_top_n(
    records: list[dict[str, Any]],
    model_all_ids: dict[str, set[str]],
    stage1_specs: list[dict[str, Any]],
    stage1_rankings: dict[str, list[list[str]]],
    cache: dict[str, Any],
    *,
    top_n_values: tuple[int, ...] = (0, 10, 16, 20, 32, 50),
) -> pd.DataFrame:
    """Offline sweep of Reranker Top-N cutoff across all Stage-1 specs."""
    scores_map: dict[str, dict[str, float]] = cache.get("scores") or {}
    ms_per_doc = float((cache.get("meta") or {}).get("ms_per_doc", 0.0))
    rows: list[dict[str, Any]] = []

    for spec in stage1_specs:
        ranked_lists = stage1_rankings[spec["key"]]
        for n_val in top_n_values:
            pq: list[dict[str, Any]] = []
            for i, rec in enumerate(records):
                query = str(rec["query"]).strip()
                expected = {str(x) for x in rec["expected_ids"]}
                final_ranked = (
                    apply_cached_rerank(ranked_lists[i], scores_map.get(query) or {}, n_val)
                    if n_val > 0
                    else ranked_lists[i]
                )
                pq.append(compute_ranked_metrics(final_ranked, model_all_ids, expected))
            agg = aggregate_metrics(pq)
            rows.append({
                "Yöntem": spec["label"],
                "Top-N": int(n_val),
                "Precision@5": agg["Precision@5"],
                "NDCG@5": agg["NDCG@5"],
                "Hit@5": agg["Hit@5"],
                "Hit@1": agg["Hit@1"],
                "MRR@5": agg["MRR@5"],
                "Recall@5": agg["Recall@5"],
                "Tahmini Rerank (ms)": round(ms_per_doc * n_val, 1) if n_val > 0 else 0.0,
            })

    return pd.DataFrame(rows)


def compute_rerank_diff(
    stage1_rows: list[dict[str, Any]],
    rerank_rows: list[dict[str, Any]],
) -> pd.DataFrame:
    """Compute per-query before/after diff sorted by Δ NDCG@5 descending."""
    diff_rows: list[dict[str, Any]] = []
    for r1, r2 in zip(stage1_rows, rerank_rows):
        diff_rows.append({
            "Kova": r1["Kova"],
            "Sorgu": r1["Sorgu"],
            "Sıra (Önce)": r1["Final #"],
            "Sıra (Sonra)": r2["Final #"],
            "P@5 (Önce)": r1["Precision@5"],
            "P@5 (Sonra)": r2["Precision@5"],
            "Δ P@5": round(float(r2["Precision@5"]) - float(r1["Precision@5"]), 3),
            "NDCG@5 (Önce)": r1["NDCG@5"],
            "NDCG@5 (Sonra)": r2["NDCG@5"],
            "Δ NDCG@5": round(float(r2["NDCG@5"]) - float(r1["NDCG@5"]), 3),
        })
    if not diff_rows:
        return pd.DataFrame()
    return pd.DataFrame(diff_rows).sort_values(["Δ NDCG@5", "Δ P@5"], ascending=False).reset_index(drop=True)

