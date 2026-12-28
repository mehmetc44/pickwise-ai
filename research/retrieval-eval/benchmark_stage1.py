"""CLI Stage-1 benchmark using the clean metrics.py + fusion.py 5-Fold CV engine."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from core.db_search import (
    compute_stage1_cache_key,
    fetch_catalog_models,
    get_retrieval_info,
    load_default_config,
    load_precomputed_cache,
    precompute_golden_stage1,
    save_precomputed_cache,
)
from core.fusion import LEXICAL_LABELS, METHOD_LABELS, run_all_methods_comparison

GOLDEN_PATH = _HERE / "golden_queries.json"


def _df_to_md(df: pd.DataFrame) -> str:
    if df.empty:
        return "_(veri yok)_"
    cols = list(df.columns)
    lines = ["| " + " | ".join(cols) + " |", "| " + " | ".join(["---"] * len(cols)) + " |"]
    for _, row in df.iterrows():
        lines.append("| " + " | ".join(str(row[c]) for c in cols) + " |")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="PickWise Stage-1 Retrieval Benchmark (5-Fold CV)")
    parser.add_argument("--stage1-pool", type=int, default=200)
    parser.add_argument("--refresh-cache", action="store_true")
    parser.add_argument("--output", type=str, default=str(_HERE / "stage1_report.md"))
    args = parser.parse_args()

    golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    if not golden:
        raise SystemExit("golden_queries.json boş!")

    db_cfg, retrieval_url = load_default_config()
    df = fetch_catalog_models(db_cfg)
    df_by_id = {row["model_group_id"]: row for row in df.to_dict(orient="records")}
    model_all_ids = {mgid: row["all_ids"] for mgid, row in df_by_id.items()}

    cache_key = compute_stage1_cache_key(golden, args.stage1_pool, db_cfg)
    records = None if args.refresh_cache else load_precomputed_cache(cache_key)
    if records is None:
        info, err = get_retrieval_info(retrieval_url)
        if info is None:
            raise SystemExit(f"Retrieval.API erişilemedi ({retrieval_url}): {err}")
        active_url = info.get("resolved_url", retrieval_url)
        print(f"Hesaplanıyor: {len(golden)} sorgu, {len(df)} model, pool={args.stage1_pool}...")
        records = precompute_golden_stage1(golden, df_by_id, db_cfg, active_url, stage1_pool=args.stage1_pool)
        save_precomputed_cache(cache_key, records)
    else:
        print(f"Disk önbelleğinden yüklendi: {len(records)} sorgu.")

    comp = run_all_methods_comparison(records, model_all_ids, n_folds=5, seed=42)
    lb = comp["leaderboard_df"][
        ["Yöntem", "En İyi Parametre", "Recall@100", "Recall@50", "Recall@20", "Recall@5", "Precision@5", "Hit@5", "MRR@5", "NDCG@5", "MAP@20", "Stage1_Obj"]
    ]
    bm = comp["bucket_matrix_df"]
    p_r50 = bm.pivot(index="Yöntem", columns="Kova", values="Recall@50").reindex(lb["Yöntem"].tolist()).reset_index()

    top_row = lb.iloc[0]
    champ_key = next(
        (k for k in comp["cv_results"] if f"{METHOD_LABELS[k[0]]} ({LEXICAL_LABELS[k[1]]})" == top_row["Yöntem"]),
        None,
    )
    hard_md = ""
    if champ_key is not None:
        hard_df = comp["cv_results"][champ_key]["oof_per_query_df"].sort_values(["Recall@50", "Recall@20", "Recall@5"]).head(10)
        hard_md = f"\n\n## 3. En Zor 10 Sorgu — {top_row['Yöntem']}\n\n" + _df_to_md(hard_df)

    report = (
        f"# PickWise Stage-1 Retrieval Benchmark ({len(golden)} Sorgu, {len(df)} Model, Pool={args.stage1_pool}, 5-Fold CV)\n\n"
        "## 1. Liderlik Tablosu (Out-of-Fold CV · Cross-Encoder Yok)\n\n"
        + _df_to_md(lb)
        + "\n\n## 2. Soru Türüne Göre `Recall@50`\n\n"
        + _df_to_md(p_r50)
        + hard_md
        + "\n"
    )
    out_path = Path(args.output)
    out_path.write_text(report, encoding="utf-8")
    print("\n" + report)
    print(f"Rapor kaydedildi: {out_path}")


if __name__ == "__main__":
    main()

