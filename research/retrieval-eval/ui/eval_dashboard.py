"""Unified 8-tab Stage-1 + Stage-2 + Side-by-Side A/B evaluation dashboard."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

import pandas as pd
import streamlit as st

from core.db_search import (
    compute_stage1_cache_key,
    load_precomputed_cache,
    precompute_golden_stage1,
    save_precomputed_cache,
)
from core.fusion import LEXICAL_LABELS
from ui.ab_tab import render_ab_tab
from ui.rerank_tab import render_reranker_tab
from ui.stage1_tabs import (
    render_baselines_tab,
    render_final_comparison_tab,
    render_method_tab,
)

def _fmt_filters(item: dict[str, Any]) -> str:
    parts: list[str] = []
    for k in ("gender", "category", "size"):
        if item.get(k):
            parts.append(f"{k}={item[k]}")
    if item.get("colors"):
        parts.append(f"colors={','.join(item['colors'])}")
    if item.get("min_price"):
        parts.append(f"min={item['min_price']}")
    if item.get("max_price"):
        parts.append(f"max={item['max_price']}")
    if item.get("filter_kids"):
        parts.append("no_kids")
    return " · ".join(parts) if parts else "-"


def render_eval_dashboard(
    golden: list[dict[str, Any]],
    df_by_id: dict[str, dict[str, Any]],
    db_cfg: dict[str, Any],
    retrieval_url: str,
    golden_path: Path,
    save_golden_fn: Callable[[Path, list[dict[str, Any]]], None],
) -> None:
    """Render the clean Stage-1 + Stage-2 + Side-by-Side A/B evaluation dashboard."""
    if not golden:
        st.info("Henüz kayıtlı golden sorgu yok.")
        return

    model_all_ids = {mgid: row["all_ids"] for mgid, row in df_by_id.items()}

    tc1, tc2, tc3 = st.columns([2.2, 1.3, 1.7], vertical_alignment="bottom")
    lex_label = tc1.radio(
        "Lexical Motor (Yöntem Sekmeleri İçin)",
        ["PG FTS (OR+GIN)", "BM25Okapi"],
        horizontal=True,
    )
    lexical_key = "bm25" if lex_label == "BM25Okapi" else "fts_or"
    stage1_pool = tc2.number_input("Aday Havuzu (Pool)", min_value=50, max_value=300, value=200, step=50)
    refresh_btn = tc3.button("⚡ Veriyi Çek / Yenile", width="stretch")

    cache_key = compute_stage1_cache_key(golden, int(stage1_pool), db_cfg)
    cached_state = st.session_state.get("stage1_eval_cache")
    records: list[dict[str, Any]] | None = None

    if not refresh_btn:
        if cached_state and cached_state.get("key") == cache_key:
            records = cached_state["records"]
        else:
            disk_records = load_precomputed_cache(cache_key)
            if disk_records is not None:
                records = disk_records
                st.session_state["stage1_eval_cache"] = {"key": cache_key, "records": records}

    if refresh_btn:
        with st.spinner(f"{len(golden)} sorgu için pgvector + PG FTS (OR & AND) + BM25Okapi hesaplanıyor..."):
            try:
                records = precompute_golden_stage1(golden, df_by_id, db_cfg, retrieval_url, stage1_pool=int(stage1_pool))
                save_precomputed_cache(cache_key, records)
                st.session_state["stage1_eval_cache"] = {"key": cache_key, "records": records}
                for key in list(st.session_state.keys()):
                    if str(key).startswith(("cv_res_", "all_comp_res")):
                        st.session_state.pop(key, None)
                st.success(f"Önbellek güncellendi ({len(records)} sorgu).")
            except Exception as exc:
                st.error(f"Veri çekme hatası: {exc}")

    with st.expander(f"📂 Golden Dataset ({len(golden)} sorgu — görmek için tıkla)", expanded=False):
        ds_rows = [
            {
                "#": i + 1,
                "Kova": g.get("bucket") or "genel",
                "Sorgu": g["query"],
                "Filtreler": _fmt_filters(g),
                "Ürün Sayısı": len(g.get("expected_ids", [])),
            }
            for i, g in enumerate(golden)
        ]
        st.dataframe(pd.DataFrame(ds_rows), width="stretch", hide_index=True)

        dc1, dc2 = st.columns([4, 1], vertical_alignment="bottom")
        del_idx = dc1.selectbox(
            "Silinecek sorgu",
            options=list(range(len(golden))),
            format_func=lambda idx: f"#{idx + 1} [{golden[idx].get('bucket', 'genel')}] {golden[idx]['query']}",
            key="eval_del_select",
        )
        if dc2.button("🗑️ Sil", width="stretch", key="eval_del_btn"):
            updated = [g for i, g in enumerate(golden) if i != del_idx]
            save_golden_fn(golden_path, updated)
            st.session_state.pop("stage1_eval_cache", None)
            st.rerun()

    if records is None:
        st.info("Sorguların `pgvector`, `PG FTS (OR & AND)` ve `BM25Okapi` adaylarını 1 kez çekmek için **⚡ Veriyi Çek / Yenile** butonuna bas. (Sonra tüm sekmeler anında çalışır.)")
        return

    st.caption(
        f"Hazır: **{len(records)}** sorgu · Pool={int(stage1_pool)} · Aktif Lexical: **`{LEXICAL_LABELS[lexical_key]}`** · "
        "Sekme 1–6: saf 1. aşama · Sekme 7: 2. aşama Reranker · Sekme 8: Yan Yana A/B Kıyaslama."
    )

    t_base, t_rrf, t_rsf, t_dbsf, t_cmnz, t_final, t_rerank, t_ab = st.tabs([
        "🏁 Tabanlar",
        "1️⃣ Weighted RRF",
        "2️⃣ Min-Max RSF",
        "3️⃣ DBSF (3σ)",
        "4️⃣ CombMNZ",
        "🏆 Final Kıyaslama",
        "🎯 2. Aşama (Reranker)",
        "⚖️ Yan Yana A/B Kıyaslama",
    ])

    with t_base:
        render_baselines_tab(records, model_all_ids)
    with t_rrf:
        render_method_tab(
            records,
            model_all_ids,
            method="rrf",
            lexical_key=lexical_key,
            description="Sıra tabanlı RRF: `w_vec / (k + rank_vec) + (1 - w_vec) / (k + rank_lex)`. Skor ölçeğinden bağımsız, outlier'a dirençli.",
        )
    with t_rsf:
        render_method_tab(
            records,
            model_all_ids,
            method="rsf",
            lexical_key=lexical_key,
            description="Skor tabanlı Min-Max RSF: Her iki motoru [0, 1]'e normalize edip `α·vec + (1-α)·lex` ile birleştirir.",
        )
    with t_dbsf:
        render_method_tab(
            records,
            model_all_ids,
            method="dbsf",
            lexical_key=lexical_key,
            description="DBSF (Qdrant 3σ): `clip((s - (μ - 3σ)) / 6σ, 0, 1)` ile outlier kırparak skorları hizalar.",
        )
    with t_cmnz:
        render_method_tab(
            records,
            model_all_ids,
            method="combmnz",
            lexical_key=lexical_key,
            description="CombMNZ: İki motorun kesişimindeki ürünlere `(1 + γ)` uzlaşı bonusu uygular.",
        )
    with t_final:
        render_final_comparison_tab(records, model_all_ids, int(stage1_pool))
    with t_rerank:
        render_reranker_tab(records, df_by_id, model_all_ids, retrieval_url)
    with t_ab:
        render_ab_tab(records, df_by_id, db_cfg, retrieval_url)
