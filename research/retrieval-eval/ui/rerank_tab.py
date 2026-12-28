"""Stage-2 Cross-Encoder Reranker evaluation tab."""

from __future__ import annotations

from typing import Any

import matplotlib.pyplot as plt
import numpy as np
import streamlit as st

from core.fusion import format_params
from core.rerank_eval import (
    build_stage1_specs,
    clear_rerank_cache,
    collect_stage1_rankings,
    compute_missing_candidates,
    compute_rerank_diff,
    evaluate_stage2_configs,
    load_rerank_cache,
    save_stage2_results_json,
    score_missing_candidates,
    sweep_rerank_top_n,
)


def render_reranker_tab(
    records: list[dict[str, Any]],
    df_by_id: dict[str, dict[str, Any]],
    model_all_ids: dict[str, set[str]],
    retrieval_url: str,
) -> None:
    st.caption(
        "2. Aşama Cross-Encoder Reranker (`Retrieval.API /rerank`): 4 Stage-1 yönteminin (`PG FTS OR+GIN`) "
        "aday birleşimi tek sefer GPU'da skorlanıp diske önbelleklenir; ardından Reranker'sız vs Reranker'lı ve "
        "farklı `Top-N` kesimleri anında kıyaslanır."
    )

    cv_results = (st.session_state.get("all_comp_res") or {}).get("cv_results")
    stage1_specs = build_stage1_specs(cv_results)
    stage1_rankings = collect_stage1_rankings(records, stage1_specs)
    cache = load_rerank_cache()

    c_pool, c_topn, c_run, c_clr = st.columns([1.2, 1.2, 2.2, 1.2], vertical_alignment="bottom")
    max_top_n = int(c_pool.selectbox("Maks. Top-N Havuzu", [32, 50], index=0, key="rr_max_top_n"))
    top_n_opts = [10, 16, 20, 32] if max_top_n == 32 else [10, 16, 20, 32, 50]
    selected_top_n = int(
        c_topn.selectbox("Kıyaslanacak Top-N", top_n_opts, index=top_n_opts.index(32), key="rr_selected_top_n")
    )
    score_btn = c_run.button(
        "🚀 Reranker Skorlarını Hesapla / Tamamla",
        type="primary",
        width="stretch",
        key="rr_score_btn",
    )
    clear_btn = c_clr.button("🗑️ Rerank Önbelleği Sil", width="stretch", key="rr_clear_btn")

    if clear_btn:
        clear_rerank_cache()
        st.rerun()

    missing_per_q, total_unique, already_cached = compute_missing_candidates(
        records, stage1_rankings, cache, max_top_n
    )
    missing_pairs = total_unique - already_cached
    ms_per_doc = float((cache.get("meta") or {}).get("ms_per_doc", 0.0))

    if score_btn:
        if missing_pairs == 0:
            st.success("Tüm aday çiftleri zaten önbellekte hazır!")
        else:
            prog_bar = st.progress(0.0, text="Reranker skorlaması başlıyor...")
            status_box = st.empty()

            def _on_progress(q_done: int, q_total: int, query: str, n_docs: int, elapsed_ms: float) -> None:
                frac = q_done / max(1, q_total)
                prog_bar.progress(frac, text=f"{q_done}/{q_total} sorgu tamamlandı — `{query[:45]}` ({n_docs} ürün)")
                status_box.caption(f"Son sorgu: {n_docs} ürün / {elapsed_ms:.0f} ms (disk önbelleği güncellendi)")

            try:
                score_missing_candidates(
                    records,
                    df_by_id,
                    retrieval_url,
                    stage1_rankings,
                    cache,
                    max_top_n=max_top_n,
                    chunk_size=32,
                    progress_cb=_on_progress,
                )
                prog_bar.empty()
                status_box.empty()
                st.rerun()
            except Exception as exc:
                prog_bar.empty()
                status_box.empty()
                st.error(f"Reranker skorlama hatası: {exc}")
                return

    ms_info = f" · Ölçülen hız: **`{ms_per_doc:.1f} ms/ürün`**" if ms_per_doc > 0 else ""
    st.caption(
        f"Önbellek durumu: **`{already_cached} / {total_unique}`** benzersiz `(sorgu, ürün)` çifti hazır"
        f"{ms_info} · Aktif `PG FTS (OR+GIN)` yöntemleri: "
        + ", ".join(f"`{s['label']}` ({format_params(s['params'])})" for s in stage1_specs)
    )

    if already_cached == 0:
        st.info(
            f"Henüz `0 / {total_unique}` çift hesaplandı — tüm adayları skorlamak için "
            "**🚀 Reranker Skorlarını Hesapla / Tamamla** butonuna bas."
        )
        return

    if missing_pairs > 0:
        st.warning(
            f"Kısmi sonuç gösteriliyor: **`{already_cached} / {total_unique}`** çift hesaplandı "
            f"(`{missing_pairs}` eksik). Tüm adayları tamamlamak için yukarıdaki butona bas."
        )

    eval_res = evaluate_stage2_configs(
        records,
        model_all_ids,
        stage1_specs,
        stage1_rankings,
        cache,
        top_n=selected_top_n,
    )
    sweep_vals = tuple(v for v in (0, 10, 16, 20, 32, 50) if v <= max_top_n)
    pareto_df = sweep_rerank_top_n(
        records,
        model_all_ids,
        stage1_specs,
        stage1_rankings,
        cache,
        top_n_values=sweep_vals,
    )

    if missing_pairs == 0:
        out_path = save_stage2_results_json(
            eval_res,
            pareto_df,
            n_queries=len(records),
            top_n=selected_top_n,
            max_top_n=max_top_n,
            ms_per_doc=ms_per_doc,
        )
        st.caption(f"💾 JSON kaydedildi: `{out_path.relative_to(out_path.parents[2])}`")
    else:
        if st.button("💾 Sonuçları JSON Kaydet", key="rr_save_json_btn"):
            out_path = save_stage2_results_json(
                eval_res,
                pareto_df,
                n_queries=len(records),
                top_n=selected_top_n,
                max_top_n=max_top_n,
                ms_per_doc=ms_per_doc,
            )
            st.success(f"Kaydedildi: `{out_path.relative_to(out_path.parents[2])}`")

    lb = eval_res["leaderboard_df"]
    s1_only = lb[lb["Reranker"] == "Kapalı"]
    best_overall = lb.iloc[0]
    best_s1 = s1_only.sort_values(["NDCG@5", "Precision@5"], ascending=False).iloc[0]

    # Winner Summary KPI Cards
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Genel Şampiyon (NDCG@5)", best_overall["Yöntem"])
    k2.metric(
        "Precision@5",
        f"{best_overall['Precision@5']:.4f}",
        f"{best_overall['Precision@5'] - best_s1['Precision@5']:+.4f} vs en iyi S1",
    )
    k3.metric(
        "NDCG@5",
        f"{best_overall['NDCG@5']:.4f}",
        f"{best_overall['NDCG@5'] - best_s1['NDCG@5']:+.4f} vs en iyi S1",
    )
    k4.metric("Hit@5 / Hit@1", f"{best_overall['Hit@5']:.4f}", f"Hit@1: {best_overall['Hit@1']:.4f}")

    # Main Leaderboard Table
    st.markdown(f"### 🥇 1. Aşama vs 2. Aşama (Reranker Top-{selected_top_n})")
    display_cols = [
        "Yöntem",
        "Parametre",
        "Reranker",
        "Precision@5",
        "NDCG@5",
        "Hit@5",
        "Hit@1",
        "MRR@5",
        "Recall@5",
        "Recall@20",
        "Δ P@5",
        "Δ NDCG@5",
        "Tahmini Süre (ms)",
    ]
    st.dataframe(lb[display_cols], width="stretch", hide_index=True)

    # Chart 1: Grouped bar comparing all 8 configs
    fig1, ax1 = plt.subplots(figsize=(13.5, 4.6))
    x = np.arange(len(lb))
    w = 0.2
    for off, col in ((-1.5 * w, "Precision@5"), (-0.5 * w, "NDCG@5"), (0.5 * w, "Hit@5"), (1.5 * w, "MRR@5")):
        ax1.bar(x + off, lb[col], width=w, label=col)
    ax1.set_xticks(x)
    ax1.set_xticklabels(lb["Yöntem"].tolist(), rotation=24, ha="right", fontsize=8)
    ax1.set_ylim(0, 1.05)
    ax1.set_title(f"Reranker'sız vs Reranker (Top-{selected_top_n}) — İlk 5 Sıralama Kalitesi")
    ax1.set_ylabel("Skor")
    ax1.grid(axis="y", alpha=0.3)
    ax1.legend(ncol=4, fontsize=9)
    plt.tight_layout()
    st.pyplot(fig1)
    plt.close(fig1)

    # Chart 2: Top-N Pareto Curves
    if not pareto_df.empty:
        st.markdown("### 📈 Top-N Pareto Eğrisi (Kalite vs Rerank Maliyeti)")
        fig2, (pa1, pa2) = plt.subplots(1, 2, figsize=(14.0, 4.2))
        x_labels = [
            f"Top-{n}\n({(ms_per_doc * n) / 1000:.1f}s)" if (n > 0 and ms_per_doc > 0) else ("Yok\n(0s)" if n == 0 else f"Top-{n}")
            for n in sweep_vals
        ]
        for ax, metric_col, title in (
            (pa1, "NDCG@5", "NDCG@5 vs Rerank Top-N"),
            (pa2, "Precision@5", "Precision@5 vs Rerank Top-N"),
        ):
            for spec in stage1_specs:
                sub = pareto_df[pareto_df["Yöntem"] == spec["label"]].sort_values("Top-N")
                ax.plot(range(len(sub)), sub[metric_col], "-o", markersize=5, linewidth=1.8, label=spec["label"])
            ax.set_xticks(range(len(sweep_vals)))
            ax.set_xticklabels(x_labels, fontsize=8)
            ax.set_title(title)
            ax.set_ylabel(metric_col)
            ax.grid(True, alpha=0.3)
            ax.legend(fontsize=8)
        plt.tight_layout()
        st.pyplot(fig2)
        plt.close(fig2)

    # Bucket Breakdown
    bucket_df = eval_res["bucket_df"]
    if not bucket_df.empty:
        st.markdown("### 🧩 Soru Türüne Göre Reranker Etkisi (`NDCG@5` & `Precision@5`)")
        order = lb["Yöntem"].tolist()
        p_ndcg = bucket_df.pivot(index="Yöntem", columns="Kova", values="NDCG@5").reindex(order)
        p_prec = bucket_df.pivot(index="Yöntem", columns="Kova", values="Precision@5").reindex(order)
        bc1, bc2 = st.columns(2)
        with bc1:
            st.caption("**NDCG@5**")
            st.dataframe(p_ndcg, width="stretch")
        with bc2:
            st.caption("**Precision@5**")
            st.dataframe(p_prec, width="stretch")

    # Query-Level Diff Expander
    with st.expander("🔍 Reranker Nerede Kazandırdı / Kaybettirdi?", expanded=False):
        spec_labels = {s["key"]: s["label"] for s in stage1_specs}
        chosen_key = st.selectbox(
            "İncelenecek 1. Aşama Yöntemi",
            options=list(spec_labels.keys()),
            format_func=lambda k: spec_labels[k],
            key="rr_diff_spec_select",
        )
        s1_lbl, rr_lbl = eval_res["spec_pairs"][chosen_key]
        diff_df = compute_rerank_diff(
            eval_res["per_query_by_label"][s1_lbl],
            eval_res["per_query_by_label"][rr_lbl],
        )
        if not diff_df.empty:
            st.dataframe(diff_df, width="stretch", hide_index=True)
