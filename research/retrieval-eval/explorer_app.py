"""Lab Görsel Arama Gezgini & Golden Test Seti Oluşturucu (Streamlit)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import streamlit as st
import torch
from rank_bm25 import BM25Okapi
from sentence_transformers import SentenceTransformer

REPO_ROOT = Path(__file__).resolve().parents[2]
_SHARED_BASE = REPO_ROOT if (REPO_ROOT / "shared" / "retrieval").exists() else (REPO_ROOT / "archive")
if str(_SHARED_BASE) not in sys.path:
    sys.path.insert(0, str(_SHARED_BASE))

from shared.retrieval import (
    AVAILABLE_RERANKERS,
    RRF_MODES,
    build_bm25_text,
    build_embedding_text,
    build_reranker_text,
    encode_texts,
    load_embedder,
    load_reranker as load_shared_reranker,
    resolve_device,
    score_reranker_pairs,
    settings,
    tokenize_tr,
)

DATA_PATH = _SHARED_BASE / "shared" / "data" / "koton_models.csv"
EMB_CACHE_PATH = Path(__file__).resolve().parent / ".cache_embeddings.npz"
GOLDEN_PATH = Path(__file__).resolve().parent / "golden_queries.json"
RERANKER_MODELS = ["Kapalı (Sadece 1. Aşama)", *AVAILABLE_RERANKERS]


def compute_ranks(scores: np.ndarray) -> np.ndarray:
    order = np.argsort(-scores)
    ranks = np.empty_like(order)
    ranks[order] = np.arange(1, len(scores) + 1)
    return ranks


@st.cache_data
def load_products(mtime_ns: int = 0) -> pd.DataFrame:
    _ = mtime_ns
    df = pd.read_csv(
        DATA_PATH,
        dtype={"model_group_id": str, "representative_product_id": str},
    ).fillna("")
    df["product_id"] = df["representative_product_id"]
    df["attrs_dict"] = df["attributes"].apply(lambda x: json.loads(x) if x else {})
    df["colors_list"] = df["colors"].apply(lambda x: json.loads(x) if x else [])
    df["color_options_list"] = df["color_options"].apply(lambda x: json.loads(x) if x else [])
    df["color"] = df["colors_list"].apply(lambda cs: ", ".join(cs))
    df["price"] = df["color_options_list"].apply(lambda opts: opts[0].get("price", "") if opts else "")
    df["currency"] = "TRY"
    df["images_list"] = df["color_options_list"].apply(
        lambda opts: opts[0].get("images", []) if opts else []
    )
    return df


@st.cache_resource
def load_search_engine(mtime_ns: int):
    df = load_products(mtime_ns)
    device = resolve_device()
    model = load_embedder(device=device)

    doc_embs: np.ndarray | None = None
    if EMB_CACHE_PATH.exists():
        try:
            cached = np.load(EMB_CACHE_PATH)
            if int(cached["mtime_ns"]) == mtime_ns and len(cached["doc_embs"]) == len(df):
                doc_embs = np.asarray(cached["doc_embs"], dtype=np.float32)
        except Exception:
            doc_embs = None

    if doc_embs is None:
        doc_texts = [build_embedding_text(r) for _, r in df.iterrows()]
        doc_embs = encode_texts(model, doc_texts, show_progress_bar=False)
        np.savez_compressed(EMB_CACHE_PATH, mtime_ns=np.int64(mtime_ns), doc_embs=doc_embs)

    bm25 = BM25Okapi([tokenize_tr(build_bm25_text(r)) for _, r in df.iterrows()])
    device_label = f"GPU ({torch.cuda.get_device_name(0)})" if device == "cuda" else "CPU"
    return model, doc_embs, bm25, device_label


def resolve_rrf_weights(
    query: str, rrf_mode: str, manual_w_emb: float, bm25_raw: np.ndarray
) -> tuple[str, float, float]:
    """Sorgunun yapısına göre Weighted RRF ağırlıklarını (w_emb, w_bm25) belirler."""
    if rrf_mode in RRF_MODES:
        w_emb, w_bm25 = RRF_MODES[rrf_mode]
        return rrf_mode, w_emb, w_bm25
    if rrf_mode == "manual":
        return "manual", manual_w_emb, round(1.0 - manual_w_emb, 2)

    # Otomatik mod: sayısal değer/ID veya güçlü BM25 eşleşmesi varsa exact, zayıfsa semantic
    tokens = tokenize_tr(query)
    has_numeric = any(any(ch.isdigit() for ch in t) for t in tokens)
    bm25_max = float(bm25_raw.max()) if len(bm25_raw) else 0.0
    if has_numeric or bm25_max >= 5.5:
        w_emb, w_bm25 = RRF_MODES["exact"]
        return "exact", w_emb, w_bm25
    if bm25_max < 2.0:
        w_emb, w_bm25 = RRF_MODES["semantic"]
        return "semantic", w_emb, w_bm25
    w_emb, w_bm25 = RRF_MODES["balanced"]
    return "balanced", w_emb, w_bm25


def run_search(
    query: str,
    method: str,
    beta: float,
    rrf_k: int,
    model: SentenceTransformer,
    doc_embs: np.ndarray,
    bm25: BM25Okapi,
    rrf_mode: str = "auto",
    manual_w_emb: float = 0.50,
) -> pd.DataFrame:
    df = load_products(DATA_PATH.stat().st_mtime_ns).copy()
    q_emb = np.asarray(model.encode(query, normalize_embeddings=True, show_progress_bar=False), dtype=np.float32)

    emb_sim = doc_embs @ q_emb
    bm25_raw = np.asarray(bm25.get_scores(tokenize_tr(query)), dtype=np.float32)
    b_min, b_max = float(bm25_raw.min()), float(bm25_raw.max())
    bm25_norm = (bm25_raw - b_min) / (b_max - b_min) if b_max > b_min else np.zeros_like(bm25_raw)

    rank_emb = compute_ranks(emb_sim)
    rank_bm25 = compute_ranks(bm25_norm)

    resolved_mode, w_emb, w_bm25 = resolve_rrf_weights(query, rrf_mode, manual_w_emb, bm25_raw)

    if method == "Embedding":
        final_score = emb_sim
    elif method == "BM25":
        final_score = bm25_norm
    elif method == "RRF":
        bm25_term = np.where(bm25_norm > 0, w_bm25 / (rrf_k + rank_bm25), 0.0)
        final_score = (w_emb / (rrf_k + rank_emb)) + bm25_term
    else:
        final_score = beta * emb_sim + (1.0 - beta) * bm25_norm

    df["final_score"] = final_score
    df["emb_sim"] = emb_sim
    df["BM25_raw"] = bm25_raw
    df["BM25_norm"] = bm25_norm
    df["rank_emb"] = rank_emb
    df["rank_BM25"] = rank_bm25

    df = df.sort_values("final_score", ascending=False).reset_index(drop=True)
    df["rank_final"] = np.arange(1, len(df) + 1)
    df["rank_stage1"] = df["rank_final"]
    df["rerank_score"] = np.nan
    df.attrs["rrf_info"] = (resolved_mode, w_emb, w_bm25, b_max)
    return df


@st.cache_resource(max_entries=1)
def load_reranker(model_id: str):
    return load_shared_reranker(model_id)


def apply_reranker(query: str, res_df: pd.DataFrame, reranker_id: str, top_n: int) -> pd.DataFrame:
    if reranker_id == RERANKER_MODELS[0]:
        return res_df

    tok, mdl, device = load_reranker(reranker_id)
    candidates = res_df.head(top_n).copy()
    rest = res_df.iloc[top_n:].copy()

    docs = [build_reranker_text(r) for _, r in candidates.iterrows()]
    scores = score_reranker_pairs(tok, mdl, device, query, docs)

    candidates["rerank_score"] = scores
    candidates = candidates.sort_values("rerank_score", ascending=False).reset_index(drop=True)
    combined = pd.concat([candidates, rest], ignore_index=True)
    combined["rank_final"] = np.arange(1, len(combined) + 1)
    combined.attrs["rrf_info"] = res_df.attrs.get("rrf_info")
    return combined


def score_golden_set(
    golden: list[dict],
    method: str,
    beta: float,
    rrf_k: int,
    model: SentenceTransformer,
    doc_embs: np.ndarray,
    bm25: BM25Okapi,
    rrf_mode: str = "auto",
    manual_w_emb: float = 0.50,
    reranker_id: str = RERANKER_MODELS[0],
    rerank_top_n: int = 25,
) -> tuple[dict, list[dict]]:
    recalls_10, mrrs_5, top1s = [], [], []
    detail_rows = []
    for g in golden:
        res = run_search(
            g["query"], method, beta, rrf_k, model, doc_embs, bm25, rrf_mode=rrf_mode, manual_w_emb=manual_w_emb
        )
        res = apply_reranker(g["query"], res, reranker_id, rerank_top_n)
        expected = set(map(str, g["expected_ids"]))
        top10_ids = res.head(10)["product_id"].tolist()

        hits10 = sum(1 for pid in top10_ids if pid in expected)
        recalls_10.append(hits10 / len(expected))

        rr = 0.0
        first_rank = None
        for r_idx, pid in enumerate(res["product_id"].tolist(), 1):
            if pid in expected:
                first_rank = r_idx
                if r_idx <= 5:
                    rr = 1.0 / r_idx
                break
        mrrs_5.append(rr)
        top1s.append(1.0 if first_rank == 1 else 0.0)
        detail_rows.append({
            "Sorgu": g["query"],
            "Beklenen": ", ".join(g["expected_ids"]),
            "İlk Eşleşme Sırası": first_rank,
            "1. Sırada Gelen": f"{res.iloc[0]['product_id']} ({res.iloc[0]['name'][:32]})",
        })

    metrics = {
        "Recall@10": round(float(np.mean(recalls_10)), 4),
        "MRR@5": round(float(np.mean(mrrs_5)), 4),
        "Top1_Acc": round(float(np.mean(top1s)), 4),
    }
    return metrics, detail_rows


def _eval_rank_order(order_idx: np.ndarray, pids: np.ndarray, expected: set[str]) -> tuple[float, float, float]:
    top10 = pids[order_idx[:10]]
    recall10 = sum(1 for p in top10 if p in expected) / len(expected)
    rr = 0.0
    top1 = 0.0
    for r_idx, pid in enumerate(pids[order_idx], 1):
        if pid in expected:
            if r_idx == 1:
                top1 = 1.0
            if r_idx <= 5:
                rr = 1.0 / r_idx
            break
    return recall10, rr, top1


def run_hyperparameter_grid_search(
    golden: list[dict],
    df: pd.DataFrame,
    model: SentenceTransformer,
    doc_embs: np.ndarray,
    bm25: BM25Okapi,
):
    """Lineer, Sabit RRF ve Weighted RRF için tüm hiperparametre uzayını hızlıca tarar."""
    pids = df["product_id"].to_numpy()
    precomputed = []
    for g in golden:
        q_emb = np.asarray(
            model.encode(g["query"], normalize_embeddings=True, show_progress_bar=False),
            dtype=np.float32,
        )
        emb_sim = doc_embs @ q_emb
        bm25_raw = np.asarray(bm25.get_scores(tokenize_tr(g["query"])), dtype=np.float32)
        b_min, b_max = float(bm25_raw.min()), float(bm25_raw.max())
        bm25_norm = (bm25_raw - b_min) / (b_max - b_min) if b_max > b_min else np.zeros_like(bm25_raw)
        precomputed.append({
            "emb_sim": emb_sim,
            "bm25_norm": bm25_norm,
            "rank_emb": compute_ranks(emb_sim),
            "rank_bm25": compute_ranks(bm25_norm),
            "expected": set(map(str, g["expected_ids"])),
        })

    betas = np.round(np.linspace(0.0, 1.0, 21), 2)
    lin_rows = []
    for b in betas:
        r10s, mrrs, t1s = [], [], []
        for p in precomputed:
            score = b * p["emb_sim"] + (1.0 - b) * p["bm25_norm"]
            r10, rr, t1 = _eval_rank_order(np.argsort(-score), pids, p["expected"])
            r10s.append(r10)
            mrrs.append(rr)
            t1s.append(t1)
        lin_rows.append({
            "beta": float(b),
            "Recall@10": float(np.mean(r10s)),
            "MRR@5": float(np.mean(mrrs)),
            "Top1_Acc": float(np.mean(t1s)),
        })
    lin_df = pd.DataFrame(lin_rows)
    lin_df["Combined"] = 0.5 * lin_df["Recall@10"] + 0.5 * lin_df["MRR@5"]

    k_vals = [1, 3, 5, 10, 15, 20, 30, 45, 60]
    w_vals = np.round(np.linspace(0.0, 1.0, 21), 2)
    rrf_rows = []
    for k in k_vals:
        for w_e in w_vals:
            w_b = round(1.0 - float(w_e), 2)
            r10s, mrrs, t1s = [], [], []
            for p in precomputed:
                bm25_term = np.where(p["bm25_norm"] > 0, w_b / (k + p["rank_bm25"]), 0.0)
                score = (float(w_e) / (k + p["rank_emb"])) + bm25_term
                r10, rr, t1 = _eval_rank_order(np.argsort(-score), pids, p["expected"])
                r10s.append(r10)
                mrrs.append(rr)
                t1s.append(t1)
            rrf_rows.append({
                "k": int(k),
                "w_emb": float(w_e),
                "w_bm25": w_b,
                "Recall@10": float(np.mean(r10s)),
                "MRR@5": float(np.mean(mrrs)),
                "Top1_Acc": float(np.mean(t1s)),
            })
    rrf_df = pd.DataFrame(rrf_rows)
    rrf_df["Combined"] = 0.5 * rrf_df["Recall@10"] + 0.5 * rrf_df["MRR@5"]
    return lin_df, rrf_df, k_vals, w_vals


def load_golden_set() -> list[dict]:
    if not GOLDEN_PATH.exists():
        return []
    return json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))


def save_golden_set(items: list[dict]) -> None:
    GOLDEN_PATH.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> None:
    st.set_page_config(page_title="PickWise Lab Explorer", layout="wide")
    st.title("🧪 PickWise Lab — Görsel Arama & Test Seti Paneli")

    mtime_ns = DATA_PATH.stat().st_mtime_ns
    df = load_products(mtime_ns)
    model, doc_embs, bm25, device_label = load_search_engine(mtime_ns)
    golden = load_golden_set()

    with st.sidebar:
        st.header("⚙️ Arama Ayarları")
        st.caption(f"Cihaz: **{device_label}**")
        st.caption("Tek birleşik Embedding (`başlık + açıklama + özellikler + kategori`) + `BM25`")

        method_label = st.radio(
            "Birleştirme Yöntemi",
            [
                "RRF (Reciprocal Rank Fusion)",
                "Lineer (β·Emb + (1-β)·BM25)",
                "Sadece Embedding",
                "Sadece BM25",
            ],
        )
        rrf_mode = "auto"
        manual_w_emb = 0.50
        if method_label.startswith("RRF"):
            method = "RRF"
            rrf_k = st.slider("k (RRF sabiti)", 1, 60, 10, 1)
            mode_choice = st.selectbox(
                "Weighted RRF Modu",
                [
                    "Otomatik (Sorguya Göre)",
                    "balanced (0.50 Emb / 0.50 BM25)",
                    "exact (0.35 Emb / 0.65 BM25)",
                    "semantic (0.80 Emb / 0.20 BM25)",
                    "Özel Ağırlık",
                ],
            )
            if mode_choice.startswith("Otomatik"):
                rrf_mode = "auto"
            elif mode_choice.startswith("balanced"):
                rrf_mode = "balanced"
            elif mode_choice.startswith("exact"):
                rrf_mode = "exact"
            elif mode_choice.startswith("semantic"):
                rrf_mode = "semantic"
            else:
                rrf_mode = "manual"
                manual_w_emb = st.slider("w_emb (Embedding RRF ağırlığı)", 0.0, 1.0, 0.50, 0.05)
                st.caption(f"w_bm25 = **{1.0 - manual_w_emb:.2f}**")
            beta = 0.50
        elif method_label.startswith("Lineer"):
            method = "Linear"
            beta = st.slider("β (Embedding ağırlığı)", 0.0, 1.0, 0.70, 0.05)
            st.caption(f"1 - β (BM25 ağırlığı) = **{1.0 - beta:.2f}**")
            rrf_k = 10
        elif method_label == "Sadece Embedding":
            method, beta, rrf_k = "Embedding", 1.0, 10
        else:
            method, beta, rrf_k = "BM25", 0.0, 10

        top_k = st.slider("Gösterilecek ürün sayısı", 5, 100, 100, 5)
        st.divider()
        st.subheader("🎯 2. Aşama: Cross-Encoder Reranker")
        reranker_id = st.selectbox("Reranker Modeli", RERANKER_MODELS)
        rerank_top_n = st.slider("Rerank Aday Sayısı (Top-N)", 10, 100, 100, 5)
        st.divider()
        st.metric("Kayıtlı Test Sorgusu", len(golden))
        st.caption(f"Dosya: `{GOLDEN_PATH.name}`")

    tab_search, tab_catalog, tab_eval = st.tabs(
        ["🔍 Canlı Arama & Etiketleme", f"📦 Katalog ({len(df)} Model)", "🎯 Golden Test Seti & Kıyaslama"]
    )

    with tab_search:
        q_col, b1_col, b2_col = st.columns([5.5, 1.5, 1.3], vertical_alignment="bottom")
        query = q_col.text_input(
            "Arama Sorgusu",
            value="tatilde giymek için kısa kot altı",
            placeholder="Örn: yüksek bel cigarette ofis pantolonu",
        )
        do_rerank = b1_col.button(
            "⚡ Rerank Yap",
            type="primary",
            disabled=(reranker_id == RERANKER_MODELS[0]),
            use_container_width=True,
        )
        reset_rerank = b2_col.button("🔄 Sıfırla", use_container_width=True)

        if reset_rerank:
            st.session_state.pop("rerank_active_sig", None)
            st.session_state.pop("rerank_cached_sig", None)
            st.session_state.pop("rerank_cached_df", None)
            st.session_state.pop("rerank_cached_info", None)

        if query.strip():
            current_sig = (
                query.strip(),
                method,
                beta,
                rrf_k,
                rrf_mode,
                manual_w_emb,
                reranker_id,
                rerank_top_n,
            )
            if do_rerank and reranker_id != RERANKER_MODELS[0]:
                st.session_state["rerank_active_sig"] = current_sig
                st.session_state.pop("rerank_cached_sig", None)

            rerank_applied = (
                reranker_id != RERANKER_MODELS[0]
                and st.session_state.get("rerank_active_sig") == current_sig
            )

            if rerank_applied and st.session_state.get("rerank_cached_sig") == current_sig:
                res_df = st.session_state["rerank_cached_df"].copy()
                res_df.attrs["rrf_info"] = st.session_state.get("rerank_cached_info")
            else:
                res_df = run_search(
                    query.strip(),
                    method,
                    beta,
                    rrf_k,
                    model,
                    doc_embs,
                    bm25,
                    rrf_mode=rrf_mode,
                    manual_w_emb=manual_w_emb,
                )
                if rerank_applied:
                    with st.spinner(f"İlk {rerank_top_n} ürün '{reranker_id.split('/')[-1]}' ile sıralanıyor..."):
                        res_df = apply_reranker(query.strip(), res_df, reranker_id, rerank_top_n)
                    st.session_state["rerank_cached_sig"] = current_sig
                    st.session_state["rerank_cached_df"] = res_df
                    st.session_state["rerank_cached_info"] = res_df.attrs.get("rrf_info")

            shown = res_df.head(top_k)

            rerank_tag = f" + {reranker_id.split('/')[-1]}" if rerank_applied else ""
            st.subheader(f"İlk {top_k} Sonuç ({method}{rerank_tag})")
            if method == "RRF":
                r_mode, w_e, w_b, b_max = res_df.attrs["rrf_info"]
                st.info(
                    f"Mod: **`{r_mode}`** | `w_emb = {w_e:.2f}` | `w_bm25 = {w_b:.2f}` "
                    f"*(En yüksek ham BM25 = {b_max:.2f})*"
                )
            selected_ids: list[str] = []

            for _, row in shown.iterrows():
                with st.container(border=True):
                    c_img, c_info, c_check = st.columns([1.1, 4.2, 1.2])
                    with c_img:
                        if row["images_list"]:
                            st.image(row["images_list"][0], use_container_width=True)
                    with c_info:
                        st.markdown(f"**#{int(row['rank_final'])} — {row['name']}**")
                        st.caption(
                            f"ID: `{row['product_id']}` | {row['category_path']} | "
                            f"Renk: **{row['color']}** | Fiyat: **{row['price']} {row['currency']}**"
                        )
                        if pd.notna(row["rerank_score"]):
                            m1, m2, m3, m4 = st.columns(4)
                            m1.metric("Rerank", f"{row['rerank_score']:.4f}", f"1. Aşama #{int(row['rank_stage1'])}")
                            m2.metric("1. Aşama", f"{row['final_score']:.4f}")
                            m3.metric("Embedding", f"{row['emb_sim']:.3f}", f"#{int(row['rank_emb'])}")
                            m4.metric("BM25", f"{row['BM25_norm']:.3f}", f"#{int(row['rank_BM25'])}")
                        else:
                            m1, m2, m3 = st.columns(3)
                            m1.metric("Final", f"{row['final_score']:.4f}")
                            m2.metric("Embedding", f"{row['emb_sim']:.3f}", f"#{int(row['rank_emb'])}")
                            m3.metric("BM25", f"{row['BM25_norm']:.3f}", f"#{int(row['rank_BM25'])}")

                        with st.expander("Açıklama, Renkler & Özellikler"):
                            st.write("**Kumaş:**", row["fabric"] or "-")
                            st.write("**Açıklama:**", row["description"] or "-")
                            st.write(f"**Renk Varyantları ({int(row['variant_count'])}):**")
                            for opt in row["color_options_list"]:
                                sizes_txt = ", ".join(opt.get("sizes", [])) or "-"
                                st.caption(f"• {opt.get('color')} (`{opt.get('product_id')}`) — {opt.get('price')} TL | Bedenler: {sizes_txt}")
                            st.json(row["attrs_dict"])
                    with c_check:
                        if st.checkbox("Doğru ürün", key=f"chk_{row['product_id']}_{query[:20]}"):
                            selected_ids.append(row["product_id"])

            with st.expander(f"➕ İlk sonuçlarda görünmeyen ürünü de ekle (Tüm {len(df)} model)"):
                all_options = {
                    f"[{r['product_id']}] {r['name']} ({r['category_path']})": r["product_id"]
                    for _, r in df.iterrows()
                }
                extra_picks = st.multiselect("Ek doğru ürünler", list(all_options.keys()))
                for label in extra_picks:
                    pid = all_options[label]
                    if pid not in selected_ids:
                        selected_ids.append(pid)

            if st.button("💾 Bu Sorguyu ve Seçilen Ürünleri Test Setine Kaydet", type="primary"):
                if not selected_ids:
                    st.warning("En az 1 doğru ürün işaretlemelisin.")
                else:
                    existing = [g for g in golden if g["query"] != query.strip()]
                    existing.append({"query": query.strip(), "expected_ids": selected_ids})
                    save_golden_set(existing)
                    st.success(f"Kaydedildi! '{query.strip()}' -> {selected_ids}")
                    st.rerun()

    with tab_catalog:
        cats = ["Tümü"] + sorted(df["category_path"].unique().tolist())
        f_col1, f_col2 = st.columns([2, 2])
        cat_filter = f_col1.selectbox("Kategori Filtresi", cats)
        text_filter = f_col2.text_input("İsim / Açıklama içinde ara", "")

        view_df = df.copy()
        if cat_filter != "Tümü":
            view_df = view_df[view_df["category_path"] == cat_filter]
        if text_filter.strip():
            q_low = text_filter.strip().lower()
            view_df = view_df[
                view_df["name"].str.lower().str.contains(q_low)
                | view_df["description"].str.lower().str.contains(q_low)
            ]

        st.write(f"Eşleşen model: **{len(view_df)}** (ilk 30 gösteriliyor)")
        cols = st.columns(3)
        for idx, (_, row) in enumerate(view_df.head(30).iterrows()):
            with cols[idx % 3]:
                with st.container(border=True):
                    if row["images_list"]:
                        st.image(row["images_list"][0], use_container_width=True)
                    st.markdown(f"**{row['name']}**")
                    st.caption(f"ID: `{row['product_id']}` | {row['color']} | {row['price']} TL")
                    st.caption(row["category_path"])
                    with st.expander("Detay"):
                        st.write(row["description"])
                        st.write("**Kumaş:**", row["fabric"])

    with tab_eval:
        if not golden:
            st.info("Henüz kayıtlı test sorgusu yok. 'Canlı Arama & Etiketleme' sekmesinden ekleyebilirsin.")
        else:
            id_to_name = dict(zip(df["product_id"], df["name"]))
            for i, g in enumerate(golden):
                c1, c2 = st.columns([5, 1])
                names_str = ", ".join(f"{pid} ({id_to_name.get(pid, '?')[:30]})" for pid in g["expected_ids"])
                c1.write(f"**{i+1}.** `{g['query']}` → {names_str}")
                if c2.button("Sil", key=f"del_{i}"):
                    golden.pop(i)
                    save_golden_set(golden)
                    st.rerun()

            st.divider()
            c_btn1, c_btn2 = st.columns(2)
            run_compare = c_btn1.button("📊 Tüm Yöntemleri Yan Yana Kıyasla", type="primary", use_container_width=True)
            run_grid = c_btn2.button("📈 Hiperparametre Optimizasyonu (Grafik)", use_container_width=True)

            if run_compare:
                comp_rows = []
                eval_configs = [
                    ("Sadece Embedding", "Embedding", "balanced", RERANKER_MODELS[0]),
                    ("Sadece BM25", "BM25", "balanced", RERANKER_MODELS[0]),
                    (f"Hybrid (Lineer β={beta})", "Linear", "balanced", RERANKER_MODELS[0]),
                    (f"Sabit RRF (0.50/0.50, k={rrf_k})", "RRF", "balanced", RERANKER_MODELS[0]),
                    (f"Weighted RRF (Otomatik, k={rrf_k})", "RRF", "auto", RERANKER_MODELS[0]),
                ]
                if reranker_id != RERANKER_MODELS[0]:
                    eval_configs.append(
                        (f"{method} + {reranker_id.split('/')[-1]} (Top-{rerank_top_n})", method, rrf_mode, reranker_id)
                    )

                for label, m_name, m_rrf_mode, m_rerank in eval_configs:
                    metrics, _ = score_golden_set(
                        golden,
                        m_name,
                        beta,
                        rrf_k,
                        model,
                        doc_embs,
                        bm25,
                        rrf_mode=m_rrf_mode,
                        manual_w_emb=manual_w_emb,
                        reranker_id=m_rerank,
                        rerank_top_n=rerank_top_n,
                    )
                    comp_rows.append({"Yöntem": label, **metrics})

                st.subheader("Yöntem Karşılaştırması")
                st.dataframe(pd.DataFrame(comp_rows), use_container_width=True)

                _, active_details = score_golden_set(
                    golden,
                    method,
                    beta,
                    rrf_k,
                    model,
                    doc_embs,
                    bm25,
                    rrf_mode=rrf_mode,
                    manual_w_emb=manual_w_emb,
                    reranker_id=reranker_id,
                    rerank_top_n=rerank_top_n,
                )
                st.subheader(f"Sorgu Bazlı Detay ({method} / {rrf_mode})")
                st.dataframe(pd.DataFrame(active_details), use_container_width=True)

            if run_grid:
                with st.spinner("Lineer, Sabit RRF ve Weighted RRF için hiperparametreler taranıyor..."):
                    lin_df, rrf_df, k_vals, w_vals = run_hyperparameter_grid_search(
                        golden, df, model, doc_embs, bm25
                    )

                best_lin = lin_df.sort_values(["Combined", "Recall@10", "MRR@5"], ascending=False).iloc[0]
                fixed_rrf_df = rrf_df[rrf_df["w_emb"] == 0.50].copy()
                best_fixed = fixed_rrf_df.sort_values(["Combined", "Recall@10", "MRR@5"], ascending=False).iloc[0]
                best_wrrf = rrf_df.sort_values(["Combined", "Recall@10", "MRR@5"], ascending=False).iloc[0]

                st.subheader("🏆 En Optimum Hiperparametreler")
                opt_table = pd.DataFrame([
                    {
                        "Yöntem": "Hybrid Lineer",
                        "Optimum Parametre": f"β = {best_lin['beta']:.2f} (BM25 = {1 - best_lin['beta']:.2f})",
                        "Recall@10": round(float(best_lin["Recall@10"]), 4),
                        "MRR@5": round(float(best_lin["MRR@5"]), 4),
                        "Top1_Acc": round(float(best_lin["Top1_Acc"]), 4),
                    },
                    {
                        "Yöntem": "Sabit RRF (0.50 / 0.50)",
                        "Optimum Parametre": f"k = {int(best_fixed['k'])}",
                        "Recall@10": round(float(best_fixed["Recall@10"]), 4),
                        "MRR@5": round(float(best_fixed["MRR@5"]), 4),
                        "Top1_Acc": round(float(best_fixed["Top1_Acc"]), 4),
                    },
                    {
                        "Yöntem": "Weighted RRF",
                        "Optimum Parametre": f"w_emb = {best_wrrf['w_emb']:.2f}, w_bm25 = {best_wrrf['w_bm25']:.2f}, k = {int(best_wrrf['k'])}",
                        "Recall@10": round(float(best_wrrf["Recall@10"]), 4),
                        "MRR@5": round(float(best_wrrf["MRR@5"]), 4),
                        "Top1_Acc": round(float(best_wrrf["Top1_Acc"]), 4),
                    },
                ])
                st.dataframe(opt_table, use_container_width=True)

                fig, axes = plt.subplots(1, 3, figsize=(17, 4.8))
                fig.suptitle(f"Hiperparametre Optimizasyonu ({len(golden)} Sorgu)", fontsize=12, fontweight="bold")

                # 1) Lineer beta değişimi
                axes[0].plot(lin_df["beta"], lin_df["Recall@10"], "-o", markersize=4, label="Recall@10")
                axes[0].plot(lin_df["beta"], lin_df["MRR@5"], "-s", markersize=4, label="MRR@5")
                axes[0].plot(lin_df["beta"], lin_df["Top1_Acc"], "--^", markersize=4, label="Top1_Acc")
                axes[0].axvline(best_lin["beta"], color="red", linestyle=":", label=f"Optimum β={best_lin['beta']:.2f}")
                axes[0].set_title("Lineer: β (Embedding Ağırlığı)")
                axes[0].set_xlabel("β")
                axes[0].set_ylabel("Skor")
                axes[0].grid(True, alpha=0.3)
                axes[0].legend(fontsize=8)

                # 2) Sabit RRF k değişimi
                axes[1].plot(fixed_rrf_df["k"], fixed_rrf_df["Recall@10"], "-o", markersize=5, label="Recall@10")
                axes[1].plot(fixed_rrf_df["k"], fixed_rrf_df["MRR@5"], "-s", markersize=5, label="MRR@5")
                axes[1].plot(fixed_rrf_df["k"], fixed_rrf_df["Top1_Acc"], "--^", markersize=5, label="Top1_Acc")
                axes[1].axvline(best_fixed["k"], color="red", linestyle=":", label=f"Optimum k={int(best_fixed['k'])}")
                axes[1].set_title("Sabit RRF (0.50/0.50): k Sabiti")
                axes[1].set_xlabel("k")
                axes[1].set_ylabel("Skor")
                axes[1].grid(True, alpha=0.3)
                axes[1].legend(fontsize=8)

                # 3) Weighted RRF Heatmap (w_emb vs k)
                piv = rrf_df.pivot(index="k", columns="w_emb", values="Combined")
                im = axes[2].imshow(piv.values, origin="lower", aspect="auto", cmap="viridis")
                axes[2].set_yticks(range(len(k_vals)))
                axes[2].set_yticklabels(k_vals)
                axes[2].set_xticks(range(0, len(w_vals), 4))
                axes[2].set_xticklabels([f"{w_vals[i]:.1f}" for i in range(0, len(w_vals), 4)])
                opt_ki = k_vals.index(int(best_wrrf["k"]))
                opt_wi = int(np.argmin(np.abs(w_vals - float(best_wrrf["w_emb"]))))
                axes[2].scatter(
                    [opt_wi], [opt_ki], color="red", marker="*", s=180,
                    label=f"Opt: w={best_wrrf['w_emb']:.2f}, k={int(best_wrrf['k'])}",
                )
                axes[2].set_title("Weighted RRF: (Recall@10 + MRR@5)/2")
                axes[2].set_xlabel("w_emb (w_bm25 = 1 - w_emb)")
                axes[2].set_ylabel("k")
                axes[2].legend(loc="lower left", fontsize=8)
                fig.colorbar(im, ax=axes[2], fraction=0.046, pad=0.04)

                plt.tight_layout()
                st.pyplot(fig)
                plt.close(fig)


if __name__ == "__main__":
    main()
