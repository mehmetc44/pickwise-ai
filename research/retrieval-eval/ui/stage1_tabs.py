"""Stage-1 retrieval evaluation tabs (baselines, 4 fusion methods, final comparison)."""

from __future__ import annotations

from typing import Any

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import streamlit as st

from core.fusion import (
    LEXICAL_LABELS,
    METHOD_LABELS,
    evaluate_by_bucket,
    evaluate_method,
    format_params,
    optimize_method_cv,
    run_all_methods_comparison,
)
from core.rerank_eval import STAGE1_RESULTS_PATH, save_stage1_results_json

_TABLE_COLS = [
    "Recall@100",
    "Recall@50",
    "Recall@20",
    "Recall@5",
    "Precision@5",
    "Hit@5",
    "MRR@5",
    "NDCG@5",
    "MAP@20",
    "Stage1_Obj",
]


def _render_kpi_row(best_params: dict[str, Any], oof: dict[str, float], full: dict[str, float]) -> None:
    c1, c2, c3, c4, c5, c6 = st.columns(6)
    c1.metric("En İyi Parametre", format_params(best_params))
    c2.metric("Recall@100 (CV)", f"{oof['Recall@100']:.3f}", f"Full: {full['Recall@100']:.3f}")
    c3.metric("Recall@50 (CV)", f"{oof['Recall@50']:.3f}", f"Full: {full['Recall@50']:.3f}")
    c4.metric("Recall@20 (CV)", f"{oof['Recall@20']:.3f}", f"Full: {full['Recall@20']:.3f}")
    c5.metric("Recall@5 (CV)", f"{oof['Recall@5']:.3f}", f"Full: {full['Recall@5']:.3f}")
    c6.metric("Precision@5 (CV)", f"{oof['Precision@5']:.3f}", f"NDCG@5: {oof['NDCG@5']:.3f}")


def _render_1d_curve(grid_df: pd.DataFrame, x_col: str, best_val: float, title: str, x_label: str) -> None:
    fig, ax = plt.subplots(figsize=(9.5, 4.0))
    ax.plot(grid_df[x_col], grid_df["Recall@100"], "--", linewidth=1.6, label="Recall@100")
    ax.plot(grid_df[x_col], grid_df["Recall@50"], "-o", markersize=4, label="Recall@50")
    ax.plot(grid_df[x_col], grid_df["Recall@20"], "-s", markersize=4, label="Recall@20")
    ax.plot(grid_df[x_col], grid_df["Recall@5"], ":^", markersize=4, label="Recall@5")
    ax.plot(grid_df[x_col], grid_df["Precision@5"], "-.", linewidth=1.3, label="Precision@5")
    ax.axvline(best_val, color="red", linestyle=":", linewidth=1.5, label=f"En İyi {x_col}={best_val:.2f}")
    ax.set_title(title)
    ax.set_xlabel(x_label)
    ax.set_ylabel("Skor")
    ax.grid(True, alpha=0.3)
    ax.legend(ncol=3, fontsize=8)
    plt.tight_layout()
    st.pyplot(fig)
    plt.close(fig)


def _render_2d_heatmap(
    grid_df: pd.DataFrame,
    row_col: str,
    col_col: str,
    best_row: Any,
    best_col: Any,
    title: str,
    x_label: str,
    y_label: str,
) -> None:
    piv = grid_df.pivot(index=row_col, columns=col_col, values="Stage1_Obj")
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14, 4.3))

    im = ax1.imshow(piv.values, origin="lower", aspect="auto", cmap="viridis")
    ax1.set_yticks(range(len(piv.index)))
    ax1.set_yticklabels([str(v) for v in piv.index])
    step = max(1, len(piv.columns) // 6)
    ax1.set_xticks(range(0, len(piv.columns), step))
    ax1.set_xticklabels([f"{piv.columns[i]:.2f}" for i in range(0, len(piv.columns), step)])
    ri = list(piv.index).index(best_row)
    ci = int(np.argmin(np.abs(np.array(piv.columns, dtype=float) - float(best_col))))
    ax1.scatter([ci], [ri], color="red", marker="*", s=180, label=f"Opt ({col_col}={best_col:.2f}, {row_col}={best_row})")
    ax1.set_title(title)
    ax1.set_xlabel(x_label)
    ax1.set_ylabel(y_label)
    ax1.legend(loc="lower left", fontsize=8)
    fig.colorbar(im, ax=ax1, fraction=0.046, pad=0.04)

    slice_df = grid_df[grid_df[row_col] == best_row].sort_values(col_col)
    ax2.plot(slice_df[col_col], slice_df["Recall@100"], "--", label="Recall@100")
    ax2.plot(slice_df[col_col], slice_df["Recall@50"], "-o", markersize=4, label="Recall@50")
    ax2.plot(slice_df[col_col], slice_df["Recall@20"], "-s", markersize=4, label="Recall@20")
    ax2.plot(slice_df[col_col], slice_df["Recall@5"], ":^", markersize=4, label="Recall@5")
    ax2.axvline(float(best_col), color="red", linestyle=":", label=f"Opt {col_col}={best_col:.2f}")
    ax2.set_title(f"{row_col}={best_row} iken Recall Eğrileri")
    ax2.set_xlabel(x_label)
    ax2.set_ylabel("Recall")
    ax2.grid(True, alpha=0.3)
    ax2.legend(fontsize=8)

    plt.tight_layout()
    st.pyplot(fig)
    plt.close(fig)


def _render_bucket_bars(bucket_df: pd.DataFrame, title: str) -> None:
    if bucket_df.empty:
        return
    fig, ax = plt.subplots(figsize=(9.5, 3.8))
    x = np.arange(len(bucket_df))
    w = 0.2
    for offset, col in ((-1.5 * w, "Recall@100"), (-0.5 * w, "Recall@50"), (0.5 * w, "Recall@20"), (1.5 * w, "Recall@5")):
        ax.bar(x + offset, bucket_df[col], width=w, label=col)
    ax.set_xticks(x)
    ax.set_xticklabels([f"{r['Kova']} ({int(r['Sorgu'])})" for _, r in bucket_df.iterrows()])
    ax.set_ylim(0, 1.05)
    ax.set_title(title)
    ax.set_ylabel("Recall")
    ax.grid(axis="y", alpha=0.3)
    ax.legend(ncol=4, fontsize=8)
    plt.tight_layout()
    st.pyplot(fig)
    plt.close(fig)


def _render_single_method_tab(
    records: list[dict[str, Any]],
    model_all_ids: dict[str, set[str]],
    *,
    method: str,
    lexical_key: str,
    description: str,
) -> None:
    label = METHOD_LABELS[method]
    lex_label = LEXICAL_LABELS[lexical_key]
    st.caption(description)

    state_key = f"cv_res_{method}_{lexical_key}"
    if st.button(f"🚀 {label} Optimize Et (5-Fold CV · {lex_label})", type="primary", key=f"btn_{state_key}"):
        with st.spinner(f"{label} ({lex_label}) hiperparametreleri 5-Fold CV ile taranıyor..."):
            st.session_state[state_key] = optimize_method_cv(
                records,
                model_all_ids,
                method=method,
                lexical_key=lexical_key,
                n_folds=5,
                seed=42,
            )

    res = st.session_state.get(state_key)
    if not res:
        st.info(f"Sonuçları ve grafikleri görmek için **{label} Optimize Et** butonuna bas.")
        return

    _render_kpi_row(res["best_params"], res["oof_summary"], res["best_full_summary"])

    grid_df = res["grid_df"]
    bp = res["best_params"]
    if method == "rrf":
        _render_2d_heatmap(
            grid_df,
            "k",
            "w_vec",
            bp["k"],
            bp["w_vec"],
            f"Weighted RRF: Stage1_Obj (0.5·R@50 + 0.3·R@20 + 0.2·R@5) — {lex_label}",
            "w_vec (w_lex = 1 - w_vec)",
            "k",
        )
    elif method == "combmnz":
        _render_2d_heatmap(
            grid_df,
            "gamma",
            "alpha",
            bp["gamma"],
            bp["alpha"],
            f"CombMNZ: Stage1_Obj (0.5·R@50 + 0.3·R@20 + 0.2·R@5) — {lex_label}",
            "α (pgvector ağırlığı)",
            "γ (kesişim bonusu)",
        )
    else:
        _render_1d_curve(
            grid_df.sort_values("alpha"),
            "alpha",
            float(bp["alpha"]),
            f"{label}: α Parametresine Göre Recall & Precision — {lex_label}",
            "α (pgvector ağırlığı · 1-α Lexical)",
        )

    c_left, c_right = st.columns(2)
    with c_left:
        st.markdown("**Soru Türüne Göre Out-of-Fold CV Performansı**")
        st.dataframe(res["oof_by_bucket"][["Kova", "Sorgu", "Recall@100", "Recall@50", "Recall@20", "Recall@5", "Precision@5", "NDCG@5"]], width="stretch", hide_index=True)
        _render_bucket_bars(res["oof_by_bucket"], f"{label} — Kova Bazlı Recall (OOF CV)")
    with c_right:
        st.markdown("**Soru Türüne Göre Özel En İyi Parametre**")
        st.dataframe(res["bucket_best_params"][["Kova", "Sorgu", "En İyi Parametre", "Recall@50", "Recall@20", "Recall@5", "NDCG@5"]], width="stretch", hide_index=True)
        st.markdown("**5-Fold Kararlılık Tablosu**")
        st.dataframe(res["fold_df"], width="stretch", hide_index=True)

    with st.expander("Sorgu Bazlı OOF Detayları", expanded=False):
        st.dataframe(res["oof_per_query_df"].sort_values(["Recall@50", "Recall@20", "Recall@5"]), width="stretch", hide_index=True)


def render_method_tab(
    records: list[dict[str, Any]],
    model_all_ids: dict[str, set[str]],
    *,
    method: str,
    lexical_key: str,
    description: str,
) -> None:
    _render_single_method_tab(
        records,
        model_all_ids,
        method=method,
        lexical_key=lexical_key,
        description=description,
    )


def render_baselines_tab(
    records: list[dict[str, Any]],
    model_all_ids: dict[str, set[str]],
) -> None:
    base_defs = [
        ("Sadece pgvector", "vector", "fts_or"),
        ("PG FTS (Eski AND)", "lexical", "fts_and"),
        ("PG FTS (OR+GIN)", "lexical", "fts_or"),
        ("BM25Okapi", "lexical", "bm25"),
    ]
    base_rows = []
    bucket_rows = []
    for name, m, lk in base_defs:
        s, _ = evaluate_method(records, model_all_ids, method=m, lexical_key=lk)
        base_rows.append({"Motor": name, **{k: s[k] for k in _TABLE_COLS}, "Lexical=0 (%)": s["Lexical=0 (%)"]})
        bdf = evaluate_by_bucket(records, model_all_ids, method=m, lexical_key=lk)
        for _, br in bdf.iterrows():
            bucket_rows.append({"Motor": name, "Kova": br["Kova"], "Recall@50": br["Recall@50"], "Recall@20": br["Recall@20"], "Recall@5": br["Recall@5"], "NDCG@5": br["NDCG@5"]})

    base_df = pd.DataFrame(base_rows)
    st.dataframe(base_df, width="stretch", hide_index=True)

    fig, ax = plt.subplots(figsize=(9.5, 3.8))
    x = np.arange(len(base_df))
    w = 0.2
    for off, col in ((-1.5 * w, "Recall@100"), (-0.5 * w, "Recall@50"), (0.5 * w, "Recall@20"), (1.5 * w, "Recall@5")):
        ax.bar(x + off, base_df[col], width=w, label=col)
    ax.set_xticks(x)
    ax.set_xticklabels(base_df["Motor"].tolist())
    ax.set_ylim(0, 1.05)
    ax.set_title("Tekli Motor Taban Performansları (Cross-Encoder Yok)")
    ax.set_ylabel("Recall")
    ax.grid(axis="y", alpha=0.3)
    ax.legend(ncol=4, fontsize=8)
    plt.tight_layout()
    st.pyplot(fig)
    plt.close(fig)

    st.markdown("**Soru Türüne Göre `Recall@50`**")
    bm_df = pd.DataFrame(bucket_rows).pivot(index="Motor", columns="Kova", values="Recall@50")
    st.dataframe(bm_df, width="stretch")


def render_final_comparison_tab(
    records: list[dict[str, Any]],
    model_all_ids: dict[str, set[str]],
    stage1_pool: int,
) -> None:
    if st.button("🏆 Tüm Yöntemleri Kıyasla (5-Fold CV · PG FTS & BM25)", type="primary", key="btn_final_compare"):
        with st.spinner("4 taban + 4 yöntem × 2 lexical motor (toplam 12 yapılandırma) 5-Fold CV ile kıyaslanıyor..."):
            comp_out = run_all_methods_comparison(records, model_all_ids, n_folds=5, seed=42)
            st.session_state["all_comp_res"] = comp_out
            saved_path = save_stage1_results_json(
                comp_out,
                n_queries=len(records),
                stage1_pool=int(stage1_pool),
            )
            st.session_state["stage1_saved_json_path"] = str(saved_path)

    comp = st.session_state.get("all_comp_res")
    if not comp:
        st.info("Tüm yöntemlerin en iyi hiperparametreli hallerini (hem `PG FTS OR+GIN` hem `BM25Okapi` ile) yan yana görmek için butona bas.")
    else:
        if st.session_state.get("stage1_saved_json_path") or STAGE1_RESULTS_PATH.exists():
            st.caption("💾 JSON kaydedildi: `research/retrieval-eval/results/stage1_results.json`")

        lb = comp["leaderboard_df"]
        st.markdown("### 🥇 Liderlik Tablosu (Out-of-Fold 5-Fold CV)")
        st.dataframe(
            lb[["Yöntem", "En İyi Parametre", "Recall@100", "Recall@50", "Recall@20", "Recall@5", "Precision@5", "Hit@5", "MRR@5", "NDCG@5", "MAP@20", "Stage1_Obj"]],
            width="stretch",
            hide_index=True,
        )

        # Chart 1: Recall@5/20/50/100 grouped bar across all methods
        fig1, ax1 = plt.subplots(figsize=(13.5, 4.8))
        x = np.arange(len(lb))
        w = 0.2
        for off, col in ((-1.5 * w, "Recall@100"), (-0.5 * w, "Recall@50"), (0.5 * w, "Recall@20"), (1.5 * w, "Recall@5")):
            ax1.bar(x + off, lb[col], width=w, label=col)
        ax1.set_xticks(x)
        ax1.set_xticklabels(lb["Yöntem"].tolist(), rotation=28, ha="right", fontsize=8)
        ax1.set_ylim(0, 1.05)
        ax1.set_title("Tüm Yöntemler: Recall@100 / @50 / @20 / @5 (5-Fold CV)")
        ax1.set_ylabel("Recall")
        ax1.grid(axis="y", alpha=0.3)
        ax1.legend(ncol=4, fontsize=9)
        plt.tight_layout()
        st.pyplot(fig1)
        plt.close(fig1)

        # Chart 2: Method x Bucket Heatmap (Recall@50 & NDCG@5)
        bm = comp["bucket_matrix_df"]
        if not bm.empty:
            st.markdown("### 🧩 Soru Türüne Göre Performans (`Recall@50` & `NDCG@5`)")
            p_r50 = bm.pivot(index="Yöntem", columns="Kova", values="Recall@50").reindex(lb["Yöntem"].tolist())
            p_ndcg = bm.pivot(index="Yöntem", columns="Kova", values="NDCG@5").reindex(lb["Yöntem"].tolist())

            fig2, (ha1, ha2) = plt.subplots(1, 2, figsize=(15, 5.2))
            for ax, piv, ttl in ((ha1, p_r50, "Recall@50 (Soru Türü)"), (ha2, p_ndcg, "NDCG@5 (Soru Türü)")):
                im = ax.imshow(piv.values, aspect="auto", cmap="YlGn", vmin=0.0, vmax=1.0)
                ax.set_xticks(range(len(piv.columns)))
                ax.set_xticklabels(piv.columns.tolist())
                ax.set_yticks(range(len(piv.index)))
                ax.set_yticklabels(piv.index.tolist(), fontsize=8)
                for ri in range(len(piv.index)):
                    for ci in range(len(piv.columns)):
                        val = piv.values[ri, ci]
                        if not np.isnan(val):
                            ax.text(ci, ri, f"{val:.2f}", ha="center", va="center", fontsize=8, color="black")
                ax.set_title(ttl)
                fig2.colorbar(im, ax=ax, fraction=0.046, pad=0.04)
            plt.tight_layout()
            st.pyplot(fig2)
            plt.close(fig2)

        # Chart 3: Head-to-head PG FTS (OR+GIN) vs BM25Okapi
        hyb = lb[lb["Tür"].str.contains("CV")].copy()
        if not hyb.empty:
            st.markdown("### ⚔️ PG FTS (OR+GIN) vs BM25Okapi (Kafa Kafaya)")
            fts_part = hyb[hyb["Lexical"] == "PG FTS (OR+GIN)"].sort_values("Stage1_Obj", ascending=False).iloc[0]
            bm_part = hyb[hyb["Lexical"] == "BM25Okapi"].sort_values("Stage1_Obj", ascending=False).iloc[0]
            h2h_cols = ["Recall@100", "Recall@50", "Recall@20", "Recall@5", "Precision@5", "NDCG@5"]
            h2h_df = pd.DataFrame([
                {"Şampiyon": fts_part["Yöntem"], **{c: fts_part[c] for c in h2h_cols}},
                {"Şampiyon": bm_part["Yöntem"], **{c: bm_part[c] for c in h2h_cols}},
            ])
            st.dataframe(h2h_df, width="stretch", hide_index=True)

        # Hardest 10 queries for overall champion
        top_row = lb.iloc[0]
        champ_key = next(
            (k for k in comp["cv_results"] if f"{METHOD_LABELS[k[0]]} ({LEXICAL_LABELS[k[1]]})" == top_row["Yöntem"]),
            None,
        )
        if champ_key is not None:
            st.markdown(f"### 🔍 En Zor 10 Sorgu — `{top_row['Yöntem']}` (OOF CV)")
            hard_df = comp["cv_results"][champ_key]["oof_per_query_df"].sort_values(["Recall@50", "Recall@20", "Recall@5"]).head(10)
            st.dataframe(hard_df, width="stretch", hide_index=True)
