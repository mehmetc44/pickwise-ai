"""Clean Stage-1 Information Retrieval metrics and Stratified K-Fold CV helpers."""

from __future__ import annotations

import math
import random
from collections import defaultdict
from typing import Any

import numpy as np

METRIC_KEYS: tuple[str, ...] = (
    "Recall@100",
    "Recall@50",
    "Recall@20",
    "Recall@5",
    "Precision@5",
    "Hit@5",
    "Hit@1",
    "MRR@5",
    "NDCG@5",
    "MAP@20",
)
BUCKET_ORDER: tuple[str, ...] = ("exact", "semantic", "filtered", "tricky", "genel")


def compute_ranked_metrics(
    ranked_model_ids: list[str],
    model_all_ids: dict[str, set[str]],
    expected_ids: set[str],
) -> dict[str, Any]:
    """Compute Recall@5/20/50/100, Precision@5, Hit@1/5, MRR@5, NDCG@5, and MAP@20."""
    empty = {k: 0.0 for k in METRIC_KEYS}
    empty["first_rank"] = None
    if not expected_ids or not ranked_model_ids:
        return empty

    first_rank: int | None = None
    top5_hit_rows = 0
    matched: dict[int, set[str]] = {5: set(), 20: set(), 50: set(), 100: set()}
    dcg5 = 0.0
    ap20_sum = 0.0
    hits_at_20 = 0

    for rank, mgid in enumerate(ranked_model_ids, 1):
        row_ids = model_all_ids.get(mgid)
        if not row_ids:
            continue
        hits = row_ids & expected_ids
        if hits:
            if first_rank is None:
                first_rank = rank
            if rank <= 5:
                top5_hit_rows += 1
                dcg5 += 1.0 / math.log2(rank + 1)
            if rank <= 20:
                hits_at_20 += 1
                ap20_sum += hits_at_20 / rank
            for k in (5, 20, 50, 100):
                if rank <= k:
                    matched[k].update(hits)
        if rank >= 100 and first_rank is not None:
            break

    exp_len = len(expected_ids)
    ideal_5 = min(5, exp_len)
    idcg5 = sum(1.0 / math.log2(i + 1) for i in range(1, ideal_5 + 1))
    denom5 = min(5, len(ranked_model_ids))
    ideal_20 = min(20, exp_len)

    return {
        "Recall@100": len(matched[100]) / exp_len,
        "Recall@50": len(matched[50]) / exp_len,
        "Recall@20": len(matched[20]) / exp_len,
        "Recall@5": len(matched[5]) / exp_len,
        "Precision@5": (top5_hit_rows / denom5) if denom5 > 0 else 0.0,
        "Hit@5": 1.0 if (first_rank is not None and first_rank <= 5) else 0.0,
        "Hit@1": 1.0 if first_rank == 1 else 0.0,
        "MRR@5": (1.0 / first_rank) if (first_rank is not None and first_rank <= 5) else 0.0,
        "NDCG@5": (dcg5 / idcg5) if idcg5 > 0 else 0.0,
        "MAP@20": (ap20_sum / ideal_20) if ideal_20 > 0 else 0.0,
        "first_rank": first_rank,
    }


def stage1_objective(summary: dict[str, float]) -> float:
    """Primary Stage-1 optimization objective prioritizing Recall@50/20/5."""
    return round(
        0.5 * float(summary.get("Recall@50", 0.0))
        + 0.3 * float(summary.get("Recall@20", 0.0))
        + 0.2 * float(summary.get("Recall@5", 0.0)),
        4,
    )


def aggregate_metrics(per_query: list[dict[str, Any]]) -> dict[str, float]:
    """Average per-query metric dicts and attach Stage1_Obj."""
    if not per_query:
        out = {k: 0.0 for k in METRIC_KEYS}
        out["Stage1_Obj"] = 0.0
        return out
    summary = {k: round(float(np.mean([float(m[k]) for m in per_query])), 4) for k in METRIC_KEYS}
    summary["Stage1_Obj"] = stage1_objective(summary)
    return summary


def make_stratified_folds(
    records: list[dict[str, Any]],
    n_folds: int = 5,
    seed: int = 42,
) -> list[tuple[list[int], list[int]]]:
    """Create deterministic bucket-stratified train/validation index splits."""
    n = len(records)
    if n < 2:
        return [([0], [0])] if n == 1 else []
    k = max(2, min(int(n_folds), n))

    by_bucket: dict[str, list[int]] = defaultdict(list)
    for idx, rec in enumerate(records):
        by_bucket[str(rec.get("bucket") or "genel")].append(idx)

    rng = random.Random(seed)
    folds: list[list[int]] = [[] for _ in range(k)]
    cursor = 0
    for bucket in sorted(by_bucket):
        indices = list(by_bucket[bucket])
        rng.shuffle(indices)
        for idx in indices:
            folds[cursor % k].append(idx)
            cursor += 1

    all_idx = set(range(n))
    splits: list[tuple[list[int], list[int]]] = []
    for val_list in folds:
        val_sorted = sorted(val_list)
        if not val_sorted:
            continue
        train_sorted = sorted(all_idx - set(val_sorted))
        splits.append((train_sorted, val_sorted))
    return splits

