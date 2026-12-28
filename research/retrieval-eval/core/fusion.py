"""Four mathematical hybrid fusion methods + Stratified 5-Fold CV hyperparameter optimization."""

from __future__ import annotations

import itertools
import math
from collections import defaultdict
from typing import Any

import pandas as pd

from core.metrics import (
    BUCKET_ORDER,
    METRIC_KEYS,
    aggregate_metrics,
    compute_ranked_metrics,
    make_stratified_folds,
)

RankedList = list[tuple[str, float]]

METHOD_LABELS: dict[str, str] = {
    "vector": "Sadece pgvector",
    "lexical": "Sadece Lexical",
    "rrf": "Weighted RRF",
    "rsf": "Min-Max RSF",
    "dbsf": "DBSF (3σ)",
    "combmnz": "CombMNZ",
}

LEXICAL_LABELS: dict[str, str] = {
    "fts_or": "PG FTS (OR+GIN)",
    "fts_and": "PG FTS (Eski AND)",
    "bm25": "BM25Okapi",
}


def _grid_values() -> dict[str, list[dict[str, Any]]]:
    weights = [round(i * 0.05, 2) for i in range(21)]
    k_vals = [1, 3, 5, 10, 15, 20, 30, 45, 60]
    gammas = [0.0, 0.1, 0.25, 0.5, 1.0]
    return {
        "rrf": [{"w_vec": w, "k": k} for k, w in itertools.product(k_vals, weights)],
        "rsf": [{"alpha": a} for a in weights],
        "dbsf": [{"alpha": a} for a in weights],
        "combmnz": [{"alpha": a, "gamma": g} for g, a in itertools.product(gammas, weights)],
    }


METHOD_GRIDS: dict[str, list[dict[str, Any]]] = _grid_values()


def _minmax_map(items: RankedList) -> dict[str, float]:
    if not items:
        return {}
    vals = [float(s) for _, s in items]
    lo, hi = min(vals), max(vals)
    span = hi - lo
    if span <= 1e-12:
        return {m: 1.0 for m, _ in items}
    return {m: (float(s) - lo) / span for m, s in items}


def _dbsf_map(items: RankedList) -> dict[str, float]:
    if not items:
        return {}
    vals = [float(s) for _, s in items]
    mean = sum(vals) / len(vals)
    var = sum((v - mean) ** 2 for v in vals) / len(vals)
    std = math.sqrt(var)
    if std <= 1e-12:
        return {m: 0.5 for m, _ in items}
    low = mean - 3.0 * std
    denom = 6.0 * std
    out: dict[str, float] = {}
    for m, s in items:
        norm = (float(s) - low) / denom
        out[m] = 0.0 if norm < 0.0 else (1.0 if norm > 1.0 else norm)
    return out


def rank_vector_only(vec_items: RankedList) -> list[str]:
    return [m for m, _ in vec_items]


def rank_lexical_only(lex_items: RankedList) -> list[str]:
    return [m for m, _ in lex_items]


def rank_rrf(vec_items: RankedList, lex_items: RankedList, *, w_vec: float = 0.5, k: int = 20) -> list[str]:
    w_lex = 1.0 - w_vec
    scores: dict[str, float] = {}
    for r, (m, _) in enumerate(vec_items, 1):
        scores[m] = scores.get(m, 0.0) + (w_vec / (k + r))
    for r, (m, _) in enumerate(lex_items, 1):
        scores[m] = scores.get(m, 0.0) + (w_lex / (k + r))
    return [m for m, _ in sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))]


def rank_rsf(vec_items: RankedList, lex_items: RankedList, *, alpha: float = 0.5) -> list[str]:
    v_norm = _minmax_map(vec_items)
    l_norm = _minmax_map(lex_items)
    beta = 1.0 - alpha
    keys = set(v_norm) | set(l_norm)
    scores = {m: alpha * v_norm.get(m, 0.0) + beta * l_norm.get(m, 0.0) for m in keys}
    return [m for m, _ in sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))]


def rank_dbsf(vec_items: RankedList, lex_items: RankedList, *, alpha: float = 0.5) -> list[str]:
    v_norm = _dbsf_map(vec_items)
    l_norm = _dbsf_map(lex_items)
    beta = 1.0 - alpha
    keys = set(v_norm) | set(l_norm)
    scores = {m: alpha * v_norm.get(m, 0.0) + beta * l_norm.get(m, 0.0) for m in keys}
    return [m for m, _ in sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))]


def rank_combmnz(
    vec_items: RankedList,
    lex_items: RankedList,
    *,
    alpha: float = 0.5,
    gamma: float = 0.5,
) -> list[str]:
    v_norm = _minmax_map(vec_items)
    l_norm = _minmax_map(lex_items)
    beta = 1.0 - alpha
    keys = set(v_norm) | set(l_norm)
    scores: dict[str, float] = {}
    for m in keys:
        in_v = m in v_norm
        in_l = m in l_norm
        base = alpha * v_norm.get(m, 0.0) + beta * l_norm.get(m, 0.0)
        mult = (1.0 + gamma) if (in_v and in_l) else 1.0
        scores[m] = base * mult
    return [m for m, _ in sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))]


def rank_by_method(
    method: str,
    vec_items: RankedList,
    lex_items: RankedList,
    params: dict[str, Any] | None = None,
) -> list[str]:
    p = params or {}
    if method == "vector":
        return rank_vector_only(vec_items)
    if method == "lexical":
        return rank_lexical_only(lex_items)
    if method == "rrf":
        return rank_rrf(vec_items, lex_items, w_vec=float(p.get("w_vec", 0.5)), k=int(p.get("k", 20)))
    if method == "rsf":
        return rank_rsf(vec_items, lex_items, alpha=float(p.get("alpha", 0.5)))
    if method == "dbsf":
        return rank_dbsf(vec_items, lex_items, alpha=float(p.get("alpha", 0.5)))
    if method == "combmnz":
        return rank_combmnz(vec_items, lex_items, alpha=float(p.get("alpha", 0.5)), gamma=float(p.get("gamma", 0.5)))
    raise ValueError(f"Bilinmeyen fusion yöntemi: {method}")


def format_params(params: dict[str, Any] | None) -> str:
    if not params:
        return "-"
    parts = []
    for k, v in params.items():
        if isinstance(v, float):
            parts.append(f"{k}={v:.2f}")
        else:
            parts.append(f"{k}={v}")
    return ", ".join(parts)


def _first_hit_rank(ranked: RankedList, model_all_ids: dict[str, set[str]], expected: set[str]) -> int | None:
    for r, (mid, _) in enumerate(ranked, 1):
        row_ids = model_all_ids.get(mid)
        if row_ids and (row_ids & expected):
            return r
    return None


def _build_detail_row(rec: dict[str, Any], model_all_ids: dict[str, set[str]], metrics: dict[str, Any]) -> dict[str, Any]:
    expected = {str(x) for x in rec["expected_ids"]}
    return {
        "Kova": rec.get("bucket") or "genel",
        "Sorgu": rec["query"],
        "Beklenen": len(expected),
        "Vector #": _first_hit_rank(rec.get("vector_ranked", []), model_all_ids, expected),
        "PG FTS #": _first_hit_rank(rec.get("fts_or", []), model_all_ids, expected),
        "BM25 #": _first_hit_rank(rec.get("bm25", []), model_all_ids, expected),
        "Final #": metrics["first_rank"],
        "Recall@5": round(float(metrics["Recall@5"]), 3),
        "Recall@20": round(float(metrics["Recall@20"]), 3),
        "Recall@50": round(float(metrics["Recall@50"]), 3),
        "Recall@100": round(float(metrics["Recall@100"]), 3),
        "Precision@5": round(float(metrics["Precision@5"]), 3),
        "NDCG@5": round(float(metrics["NDCG@5"]), 3),
    }


def evaluate_method(
    records: list[dict[str, Any]],
    model_all_ids: dict[str, set[str]],
    *,
    method: str,
    lexical_key: str = "fts_or",
    params: dict[str, Any] | None = None,
) -> tuple[dict[str, float], list[dict[str, Any]]]:
    """Evaluate a baseline or fusion method across all records."""
    per_query: list[dict[str, Any]] = []
    details: list[dict[str, Any]] = []
    lex_zeros = 0

    for rec in records:
        vec_items = rec.get("vector_ranked", [])
        lex_items = rec.get(lexical_key, [])
        if not lex_items:
            lex_zeros += 1
        ranked_ids = rank_by_method(method, vec_items, lex_items, params)
        expected = {str(x) for x in rec["expected_ids"]}
        m = compute_ranked_metrics(ranked_ids, model_all_ids, expected)
        per_query.append(m)
        details.append(_build_detail_row(rec, model_all_ids, m))

    summary = aggregate_metrics(per_query)
    summary["Lexical=0 (%)"] = round((lex_zeros / max(1, len(records))) * 100.0, 1)
    return summary, details


def evaluate_by_bucket(
    records: list[dict[str, Any]],
    model_all_ids: dict[str, set[str]],
    *,
    method: str,
    lexical_key: str = "fts_or",
    params: dict[str, Any] | None = None,
) -> pd.DataFrame:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rec in records:
        grouped[str(rec.get("bucket") or "genel")].append(rec)

    rows: list[dict[str, Any]] = []
    for bucket in BUCKET_ORDER:
        items = grouped.get(bucket)
        if not items:
            continue
        summary, _ = evaluate_method(items, model_all_ids, method=method, lexical_key=lexical_key, params=params)
        rows.append({"Kova": bucket, "Sorgu": len(items), **summary})
    return pd.DataFrame(rows)


def _rank_key(summary: dict[str, float]) -> tuple[float, float, float, float]:
    return (
        summary["Stage1_Obj"],
        summary["Recall@50"],
        summary["Recall@20"],
        summary["MRR@5"],
    )


def optimize_method_cv(
    records: list[dict[str, Any]],
    model_all_ids: dict[str, set[str]],
    *,
    method: str,
    lexical_key: str = "fts_or",
    n_folds: int = 5,
    seed: int = 42,
) -> dict[str, Any]:
    """Grid-search a fusion method and evaluate generalization with Stratified K-Fold CV."""
    if method not in METHOD_GRIDS:
        raise ValueError(f"Grid search desteklenmeyen yöntem: {method}")

    grid = METHOD_GRIDS[method]
    n_queries = len(records)
    expected_list = [{str(x) for x in rec["expected_ids"]} for rec in records]
    lex_zeros = sum(1 for rec in records if not rec.get(lexical_key))
    lex_zero_pct = round((lex_zeros / max(1, n_queries)) * 100.0, 1)

    # Precompute per-query metrics once for every grid point -> instant CV & bucket optimization
    cache_metrics: list[list[dict[str, Any]]] = []
    grid_rows: list[dict[str, Any]] = []
    for params in grid:
        pq = [
            compute_ranked_metrics(
                rank_by_method(method, rec.get("vector_ranked", []), rec.get(lexical_key, []), params),
                model_all_ids,
                expected_list[i],
            )
            for i, rec in enumerate(records)
        ]
        cache_metrics.append(pq)
        agg = aggregate_metrics(pq)
        grid_rows.append({**params, **agg})

    grid_df = pd.DataFrame(grid_rows)
    best_idx = max(range(len(grid)), key=lambda gi: _rank_key(grid_rows[gi]))
    best_params = dict(grid[best_idx])
    best_full_summary = {k: grid_rows[best_idx][k] for k in (*METRIC_KEYS, "Stage1_Obj")}
    best_full_summary["Lexical=0 (%)"] = lex_zero_pct

    # Stratified K-Fold Out-of-Fold CV
    folds = make_stratified_folds(records, n_folds=n_folds, seed=seed)
    oof_metrics: list[dict[str, Any] | None] = [None] * n_queries
    fold_rows: list[dict[str, Any]] = []

    for f_no, (train_idx, val_idx) in enumerate(folds, 1):
        best_f_gi = max(
            range(len(grid)),
            key=lambda gi: _rank_key(aggregate_metrics([cache_metrics[gi][i] for i in train_idx])),
        )
        val_pq = [cache_metrics[best_f_gi][i] for i in val_idx]
        val_agg = aggregate_metrics(val_pq)
        for i in val_idx:
            oof_metrics[i] = cache_metrics[best_f_gi][i]
        fold_rows.append({
            "Fold": f_no,
            "Eğitim": len(train_idx),
            "Test": len(val_idx),
            "Seçilen Parametre": format_params(grid[best_f_gi]),
            "Stage1_Obj": val_agg["Stage1_Obj"],
            "Recall@100": val_agg["Recall@100"],
            "Recall@50": val_agg["Recall@50"],
            "Recall@20": val_agg["Recall@20"],
            "Recall@5": val_agg["Recall@5"],
            "Precision@5": val_agg["Precision@5"],
            "NDCG@5": val_agg["NDCG@5"],
        })

    oof_valid = [m for m in oof_metrics if m is not None]
    oof_summary = aggregate_metrics(oof_valid)
    oof_summary["Lexical=0 (%)"] = lex_zero_pct

    # Out-of-Fold per-bucket breakdown + bucket-specific best params
    oof_bucket_rows: list[dict[str, Any]] = []
    bucket_best_rows: list[dict[str, Any]] = []
    bucket_to_idx: dict[str, list[int]] = defaultdict(list)
    for i, rec in enumerate(records):
        bucket_to_idx[str(rec.get("bucket") or "genel")].append(i)

    for bucket in BUCKET_ORDER:
        idxs = bucket_to_idx.get(bucket)
        if not idxs:
            continue
        b_oof = aggregate_metrics([oof_metrics[i] for i in idxs if oof_metrics[i] is not None])
        oof_bucket_rows.append({"Kova": bucket, "Sorgu": len(idxs), **b_oof})

        best_b_gi = max(
            range(len(grid)),
            key=lambda gi: _rank_key(aggregate_metrics([cache_metrics[gi][i] for i in idxs])),
        )
        b_best = aggregate_metrics([cache_metrics[best_b_gi][i] for i in idxs])
        bucket_best_rows.append({
            "Kova": bucket,
            "Sorgu": len(idxs),
            "En İyi Parametre": format_params(grid[best_b_gi]),
            **b_best,
        })

    oof_detail_rows = [
        _build_detail_row(records[i], model_all_ids, oof_metrics[i])  # type: ignore[arg-type]
        for i in range(n_queries)
        if oof_metrics[i] is not None
    ]

    return {
        "method": method,
        "lexical_key": lexical_key,
        "best_params": best_params,
        "best_full_summary": best_full_summary,
        "oof_summary": oof_summary,
        "oof_by_bucket": pd.DataFrame(oof_bucket_rows),
        "bucket_best_params": pd.DataFrame(bucket_best_rows),
        "fold_df": pd.DataFrame(fold_rows),
        "grid_df": grid_df,
        "oof_per_query_df": pd.DataFrame(oof_detail_rows),
    }


def run_all_methods_comparison(
    records: list[dict[str, Any]],
    model_all_ids: dict[str, set[str]],
    *,
    n_folds: int = 5,
    seed: int = 42,
) -> dict[str, Any]:
    """Run all 4 baselines and 4 CV-optimized fusion methods for both PG FTS (GIN) and BM25Okapi."""
    leaderboard_rows: list[dict[str, Any]] = []
    bucket_rows: list[dict[str, Any]] = []
    cv_results: dict[tuple[str, str], dict[str, Any]] = {}

    baselines = [
        ("Sadece pgvector", "vector", "fts_or"),
        ("PG FTS (Eski AND)", "lexical", "fts_and"),
        ("PG FTS (OR+GIN)", "lexical", "fts_or"),
        ("BM25Okapi", "lexical", "bm25"),
    ]
    for label, method, lex_key in baselines:
        summary, _ = evaluate_method(records, model_all_ids, method=method, lexical_key=lex_key)
        leaderboard_rows.append({
            "Yöntem": label,
            "Lexical": "-" if method == "vector" else LEXICAL_LABELS[lex_key],
            "En İyi Parametre": "-",
            "Tür": "Taban",
            **summary,
        })
        bdf = evaluate_by_bucket(records, model_all_ids, method=method, lexical_key=lex_key)
        for _, br in bdf.iterrows():
            bucket_rows.append({"Yöntem": label, "Kova": br["Kova"], "Sorgu": int(br["Sorgu"]), **{k: br[k] for k in ("Recall@100", "Recall@50", "Recall@20", "Recall@5", "Precision@5", "NDCG@5", "Stage1_Obj")}})

    for lex_key in ("fts_or", "bm25"):
        lex_label = LEXICAL_LABELS[lex_key]
        for method in ("rrf", "rsf", "dbsf", "combmnz"):
            res = optimize_method_cv(records, model_all_ids, method=method, lexical_key=lex_key, n_folds=n_folds, seed=seed)
            cv_results[(method, lex_key)] = res
            label = f"{METHOD_LABELS[method]} ({lex_label})"
            leaderboard_rows.append({
                "Yöntem": label,
                "Lexical": lex_label,
                "En İyi Parametre": format_params(res["best_params"]),
                "Tür": f"{n_folds}-Fold OOF CV",
                **res["oof_summary"],
            })
            for _, br in res["oof_by_bucket"].iterrows():
                bucket_rows.append({"Yöntem": label, "Kova": br["Kova"], "Sorgu": int(br["Sorgu"]), **{k: br[k] for k in ("Recall@100", "Recall@50", "Recall@20", "Recall@5", "Precision@5", "NDCG@5", "Stage1_Obj")}})

    leaderboard_df = pd.DataFrame(leaderboard_rows).sort_values(["Stage1_Obj", "Recall@50", "Recall@20", "MRR@5"], ascending=False).reset_index(drop=True)
    bucket_matrix_df = pd.DataFrame(bucket_rows)
    return {
        "leaderboard_df": leaderboard_df,
        "bucket_matrix_df": bucket_matrix_df,
        "cv_results": cv_results,
    }
