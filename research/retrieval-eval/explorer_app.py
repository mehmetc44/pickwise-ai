"""PickWise Live PostgreSQL Hybrid Search & 50-Query Labeling Workbench (Streamlit)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from core.db_search import (
    build_labeling_pool,
    check_search_tsv_ready,
    ensure_search_tsv_index,
    fetch_catalog_models,
    get_retrieval_info,
    load_default_config,
    run_live_search,
)
from ui.eval_dashboard import render_eval_dashboard

GOLDEN_PATH = _HERE / "golden_queries.json"
PENDING_PATH = _HERE / "pending_queries.json"


def _load_json_list(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def _save_json_list(path: Path, items: list[dict[str, Any]]) -> None:
    path.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


@st.cache_data(show_spinner="PostgreSQL kataloğu yükleniyor...")
def cached_load_catalog(host: str, port: int, dbname: str, user: str, password: str) -> pd.DataFrame:
    return fetch_catalog_models({
        "host": host,
        "port": port,
        "dbname": dbname,
        "user": user,
        "password": password,
        "connect_timeout": 5,
    })


def _extract_leaf_categories(df: pd.DataFrame) -> list[str]:
    return sorted({
        str(p).split(">")[-1].strip()
        for p in df["category_path"].dropna().tolist()
        if str(p).strip()
    })


def _extract_colors(df: pd.DataFrame) -> list[str]:
    return sorted({c for cl in df["colors_list"].tolist() for c in cl if c})


def _format_filter_summary(item: dict[str, Any]) -> str:
    parts: list[str] = []
    for k in ("gender", "category", "size", "search_mode"):
        if item.get(k):
            parts.append(f"{k}={item[k]}")
    if item.get("colors"):
        parts.append(f"colors={item['colors']}")
    if item.get("min_price"):
        parts.append(f"min={item['min_price']}")
    if item.get("max_price"):
        parts.append(f"max={item['max_price']}")
    if item.get("filter_kids"):
        parts.append("no_kids")
    return f" [{', '.join(parts)}]" if parts else ""


def _build_golden_entry(item: dict[str, Any], selected_ids: list[str]) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "query": str(item["query"]).strip(),
        "bucket": item.get("bucket") or "genel",
        "expected_ids": selected_ids,
    }
    for key in ("gender", "category", "colors", "size", "min_price", "max_price", "search_mode"):
        val = item.get(key)
        if val not in (None, "", []):
            entry[key] = val
    if item.get("filter_kids"):
        entry["filter_kids"] = True
    return entry


def main() -> None:
    st.set_page_config(page_title="PickWise Live DB Retrieval Eval", layout="wide")
    st.title("🧪 PickWise — Canlı PostgreSQL Hibrit Arama & Eval")

    default_db, default_retrieval_url = load_default_config()
    golden = _load_json_list(GOLDEN_PATH)
    pending = _load_json_list(PENDING_PATH)
    golden_by_query = {str(g["query"]).strip(): g for g in golden}

    with st.sidebar:
        conn_url_key = "retrieval_url_input"
        st.session_state.setdefault(conn_url_key, default_retrieval_url)
        current_url = str(st.session_state[conn_url_key]).rstrip("/")
        info, retrieval_err = get_retrieval_info(current_url)
        active_retrieval_url = (info or {}).get("resolved_url", current_url)

        with st.expander("🔌 PostgreSQL & Retrieval.API", expanded=(info is None)):
            db_host = st.text_input("DB Host", value=default_db["host"])
            db_port = st.number_input("DB Port", value=int(default_db["port"]), step=1)
            db_name = st.text_input("DB Name", value=default_db["dbname"])
            db_user = st.text_input("DB User", value=default_db["user"])
            db_password = st.text_input("DB Password", value=default_db["password"], type="password")
            retrieval_url = st.text_input("Retrieval.API URL", key=conn_url_key).rstrip("/")
            if st.button("🔄 DB Katalogu Yenile", width="stretch"):
                cached_load_catalog.clear()
                st.session_state.pop("precomputed_golden", None)
                st.rerun()

        db_cfg = {
            "host": db_host,
            "port": int(db_port),
            "dbname": db_name,
            "user": db_user,
            "password": db_password,
            "connect_timeout": 5,
        }

        if retrieval_url != current_url:
            info, retrieval_err = get_retrieval_info(retrieval_url)
            active_retrieval_url = (info or {}).get("resolved_url", retrieval_url)

        if info:
            st.success(f"Retrieval.API: **{info.get('device', '?').upper()}** ({info.get('gpu') or 'CPU'}) — `{active_retrieval_url}`")
        else:
            st.error(f"Retrieval.API erişilemedi ({retrieval_url}): {retrieval_err}")

        has_tsv, has_gin = check_search_tsv_ready(db_cfg)
        if has_tsv and has_gin:
            st.success("DB Index: **`search_tsv` + `GIN` Aktif**")
        else:
            st.warning("DB Index: `search_tsv` / `GIN` eksik (FTS yavaş çalışır)")
            if st.button("⚡ search_tsv + GIN Index Oluştur", width="stretch"):
                try:
                    with st.spinner("search_tsv kolonu, trigger ve GIN/HNSW indexleri oluşturuluyor..."):
                        ensure_search_tsv_index(db_cfg)
                    st.session_state.pop("precomputed_golden", None)
                    st.success("search_tsv ve GIN index hazır!")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Index oluşturma hatası: {exc}")

        st.divider()
        st.subheader("⚙️ Canlı Arama (Min-Max RSF)")
        mode_choice = st.selectbox(
            "Arama Modu",
            [
                "balanced (α=0.55)",
                "exact (α=0.35)",
                "semantic (α=0.75)",
            ],
        )
        search_mode = mode_choice.split(" ", 1)[0]
        use_reranker = st.checkbox("Reranker Aktif", value=True)
        rerank_top_n = (
            st.slider("Rerank Top-N", 8, 64, 32, 4)
            if use_reranker
            else 32
        )
        top_k = st.slider("Gösterim Sayısı", 5, 40, 20, 5)

        st.divider()
        st.metric("Golden Sorgu", f"{len(golden)} / {len(pending) or len(golden)}")

    try:
        df = cached_load_catalog(db_host, int(db_port), db_name, db_user, db_password)
    except Exception as exc:
        st.error(f"PostgreSQL bağlantısı başarısız: {exc}")
        st.info("Sol menüden `PostgreSQL & Retrieval.API` ayarlarını kontrol edip `DB Katalogu Yenile` butonuna bas.")
        return

    if df.empty:
        st.warning("`product_models` tablosu boş.")
        return

    df_by_id = {row["model_group_id"]: row for row in df.to_dict(orient="records")}
    leaf_categories = _extract_leaf_categories(df)
    all_colors = _extract_colors(df)

    st.caption(
        f"Bağlı DB: `{db_host}:{db_port}/{db_name}` | **{len(df)}** model | "
        f"Embedding dolu: **{int(df['has_embedding'].sum())}** | Etiketlenen: **{len(golden)}/{len(pending)}**"
    )

    tab_queue, tab_search, tab_catalog, tab_eval = st.tabs([
        f"📋 Etiketleme Kuyruğu ({len(golden)}/{len(pending)})",
        "🔍 Serbest Canlı Arama",
        f"📦 Canlı Katalog ({len(df)} Model)",
        "🎯 Golden Eval & Pipeline Optimizasyonu",
    ])

    # ---------------- TAB 1: 50-Query Unbiased Multi-Pool Labeling Queue ----------------
    with tab_queue:
        if not pending:
            st.info("`pending_queries.json` boş veya bulunamadı.")
        else:
            done_in_pending = sum(1 for p in pending if str(p["query"]).strip() in golden_by_query)
            st.progress(done_in_pending / len(pending), text=f"İlerleme: {done_in_pending} / {len(pending)} sorgu etiketlendi")

            fc1, fc2 = st.columns([2, 2])
            bucket_filter = fc1.selectbox("Kova Filtresi", ["Tümü", "exact", "semantic", "filtered", "tricky"])
            only_unlabeled = fc2.checkbox("Sadece etiketlenmemişler", value=False)

            visible_pending = [
                p for p in pending
                if (bucket_filter == "Tümü" or p.get("bucket") == bucket_filter)
                and (not only_unlabeled or str(p["query"]).strip() not in golden_by_query)
            ]

            if not visible_pending:
                st.success("Bu filtrede etiketlenecek sorgu kalmadı! 🎉")
            else:
                options = [p["id"] for p in visible_pending]
                id_to_item = {p["id"]: p for p in visible_pending}
                pending_next = st.session_state.pop("queue_next_id", None)
                if pending_next in options:
                    st.session_state["queue_selected_id"] = pending_next
                elif st.session_state.get("queue_selected_id") not in options:
                    st.session_state["queue_selected_id"] = options[0]

                selected_qid = st.selectbox(
                    "Sorgu Seç",
                    options=options,
                    key="queue_selected_id",
                    format_func=lambda qid: (
                        f"{'✅' if str(id_to_item[qid]['query']).strip() in golden_by_query else '⬜'} "
                        f"[{qid} | {id_to_item[qid].get('bucket', 'genel')}] {id_to_item[qid]['query']}"
                    ),
                )
                active_item = id_to_item[selected_qid]
                q_text = str(active_item["query"]).strip()
                existing_golden = golden_by_query.get(q_text)

                st.markdown(f"### `{q_text}`")
                filter_summary = _format_filter_summary(active_item)
                st.caption(
                    f"Kova: **`{active_item.get('bucket', 'genel')}`**"
                    + (f" | Filtreler:{filter_summary}" if filter_summary else " | Filtre: yok")
                )
                if active_item.get("note"):
                    st.info(f"Not: {active_item['note']}")

                pc1, pc2, pc3 = st.columns([1.4, 1.4, 2.0], vertical_alignment="bottom")
                per_source_k = pc1.slider("Kaynak başı aday (pgvector + FTS + RRF)", 6, 20, 12, 2)
                pool_use_rerank = pc2.checkbox("Havuza Reranker dahil", value=True)
                fetch_pool_btn = pc3.button("🔎 Adayları Getir (Sıralı)", type="primary", width="stretch")

                pool_cache: dict[str, tuple[pd.DataFrame, dict[str, Any]]] = st.session_state.setdefault("label_pools", {})
                if fetch_pool_btn:
                    with st.spinner("RRF+Reranker, pgvector ve PG FTS sonuçları sıralı birleştiriliyor..."):
                        try:
                            p_df, p_stats = build_labeling_pool(
                                df_by_id,
                                db_cfg,
                                active_retrieval_url,
                                active_item,
                                per_source_k=per_source_k,
                                use_reranker=pool_use_rerank,
                                rerank_top_n=rerank_top_n,
                            )
                            pool_cache[selected_qid] = (p_df, p_stats)
                        except Exception as exc:
                            st.error(f"Havuz oluşturma hatası: {exc}")

                if selected_qid in pool_cache:
                    pool_df, pool_stats = pool_cache[selected_qid]
                    st.caption(
                        f"Sıralı benzersiz aday: **{pool_stats['pool_size']}** "
                        f"(pgvector: {pool_stats['vector_count']} aday / {pool_stats['vector_ms']} ms | "
                        f"FTS: {pool_stats['fts_count']} aday / {pool_stats['fts_ms']} ms | "
                        f"Rerank: {pool_stats['rerank_ms']} ms) — *en üstte RRF+Reranker sırası, devamında ek pgvector/FTS adayları.*"
                    )

                    prechecked = set(str(x) for x in (existing_golden or {}).get("expected_ids", []))
                    selected_ids: list[str] = []

                    def _advance_next() -> None:
                        cur_idx = options.index(selected_qid)
                        for nxt in options[cur_idx + 1 :]:
                            if str(id_to_item[nxt]["query"]).strip() not in golden_by_query:
                                st.session_state["queue_next_id"] = nxt
                                return
                        if cur_idx + 1 < len(options):
                            st.session_state["queue_next_id"] = options[cur_idx + 1]

                    for row_idx, (_, row) in enumerate(pool_df.iterrows()):
                        with st.container(border=True):
                            c_img, c_info, c_chk = st.columns([1.0, 4.4, 1.2])
                            with c_img:
                                if row["images_list"]:
                                    st.image(row["images_list"][0], width="stretch")
                            with c_info:
                                st.markdown(f"**#{row_idx + 1} — {row['name']}**")
                                price_txt = f"{row['price']:.2f} {row['currency']}" if pd.notna(row["price"]) and row["price"] is not None else "-"
                                st.caption(
                                    f"ID: `{row['product_id']}` | {row['gender'] or '-'} | {row['category_path']} | "
                                    f"Renk: **{row['color'] or '-'}** | Fiyat: **{price_txt}**"
                                )
                                if row["fabric"]:
                                    st.caption(f"Kumaş: {row['fabric']}")
                                with st.expander("Açıklama, Varyantlar & Özellikler"):
                                    st.write(row["description"] or "-")
                                    for v in row["variants"]:
                                        sizes_txt = ", ".join(v["sizes"]) or "-"
                                        st.caption(f"• {v['color']} (`{v['product_id']}`) — {v['price']} {v['currency']} | {v['availability']} | Bedenler: {sizes_txt}")
                                    st.json(row["attrs_dict"])
                            with c_chk:
                                is_hit = bool(row["all_ids"] & prechecked)
                                if st.checkbox("Doğru ürün", value=is_hit, key=f"lbl_{selected_qid}_{row['model_group_id']}_{row_idx}"):
                                    selected_ids.append(row["product_id"])

                    with st.expander("➕ Havuzda olmayan ürünü katalogda ara/ekle"):
                        extra_q = st.text_input("Ürün adı veya ID ara", key=f"extra_q_{selected_qid}")
                        if extra_q.strip():
                            ql = extra_q.strip().lower()
                            matches = df[
                                df["name"].str.lower().str.contains(ql, na=False)
                                | df["product_id"].str.contains(extra_q.strip(), na=False)
                            ].head(30)
                            extra_opts = {
                                f"[{r['product_id']}] {r['name']} ({r['color']} | {r['price']} {r['currency']})": r["product_id"]
                                for _, r in matches.iterrows()
                            }
                            extra_picks = st.multiselect("Eklenecek ürünler", list(extra_opts.keys()), key=f"extra_pick_{selected_qid}")
                            for lbl in extra_picks:
                                pid = extra_opts[lbl]
                                if pid not in selected_ids:
                                    selected_ids.append(pid)

                    st.divider()
                    ab1, ab2, ab3, ab4 = st.columns([2.2, 2.2, 1.3, 1.3])
                    ab1.metric("Seçili Doğru Ürün", len(selected_ids))
                    if ab2.button("💾 Kaydet & Sonraki", type="primary", width="stretch"):
                        if not selected_ids:
                            st.warning("En az 1 doğru ürün seçmelisin (veya 'Atla'ya bas).")
                        else:
                            entry = _build_golden_entry(active_item, selected_ids)
                            updated = [g for g in golden if str(g["query"]).strip() != q_text]
                            updated.append(entry)
                            _save_json_list(GOLDEN_PATH, updated)
                            golden_by_query[q_text] = entry
                            st.session_state.pop("precomputed_golden", None)
                            _advance_next()
                            st.rerun()
                    if ab3.button("⏭️ Atla", width="stretch"):
                        _advance_next()
                        st.rerun()
                    if ab4.button("🗑️ Kuyruktan Çıkar", width="stretch"):
                        new_pending = [p for p in pending if p["id"] != selected_qid]
                        _save_json_list(PENDING_PATH, new_pending)
                        pool_cache.pop(selected_qid, None)
                        remaining = [p["id"] for p in new_pending]
                        if remaining:
                            st.session_state["queue_next_id"] = remaining[0]
                        st.rerun()
                else:
                    st.info("Bu sorgu için tarafsız aday havuzunu getirmek üzere **🔎 Adayları Getir** butonuna bas.")

    # ---------------- TAB 2: Free-Form Live Search ----------------
    with tab_search:
        q_col, b_col = st.columns([5.8, 1.4], vertical_alignment="bottom")
        query = q_col.text_input(
            "Arama Sorgusu",
            value="tok duran saç örgüsü erkek kazak",
            placeholder="Örn: yüksek bel cigarette ofis pantolonu",
        )
        run_btn = b_col.button("🚀 Canlı Ara", type="primary", width="stretch")

        with st.expander("🧰 SQL Filtreleri (search_products ile aynı)", expanded=False):
            fc1, fc2, fc3, fc4 = st.columns(4)
            f_gender = fc1.selectbox("Cinsiyet", ["Tümü", "Kadın", "Erkek"])
            f_category = fc2.selectbox("Kategori", ["Tümü", *leaf_categories])
            f_colors = fc3.multiselect("Renkler", all_colors)
            f_size = fc4.text_input("Beden (örn. M, 38)", value="")

            fc5, fc6, fc7 = st.columns([1.2, 1.2, 1.6])
            f_min_price = fc5.number_input("Min Fiyat (TL)", min_value=0.0, value=0.0, step=100.0)
            f_max_price = fc6.number_input("Max Fiyat (TL)", min_value=0.0, value=0.0, step=100.0)
            f_kids = fc7.checkbox("Çocuk/Bebek ürünlerini ele (yetişkin sorgusu)", value=False)

        gender_val = None if f_gender == "Tümü" else f_gender
        category_val = None if f_category == "Tümü" else f_category
        size_val = f_size.strip() or None
        min_p_val = float(f_min_price) if f_min_price > 0 else None
        max_p_val = float(f_max_price) if f_max_price > 0 else None

        if run_btn and query.strip():
            with st.spinner("Canlı pgvector + PostgreSQL FTS + Reranker çalışıyor..."):
                try:
                    res_df, stats = run_live_search(
                        df_by_id,
                        db_cfg,
                        active_retrieval_url,
                        query.strip(),
                        search_mode=search_mode,
                        stage1_pool=200,
                        use_reranker=use_reranker,
                        rerank_top_n=rerank_top_n,
                        filter_kids=f_kids,
                        gender=gender_val,
                        category=category_val,
                        colors=f_colors or None,
                        size=size_val,
                        min_price=min_p_val,
                        max_price=max_p_val,
                    )
                    st.session_state["last_live_result"] = (query.strip(), res_df, stats)
                except Exception as exc:
                    st.error(f"Arama hatası: {exc}")

        if "last_live_result" in st.session_state:
            last_q, res_df, stats = st.session_state["last_live_result"]
            st.subheader(f"Sonuçlar: `{last_q}`")

            t1, t2, t3, t4, t5, t6 = st.columns(6)
            t1.metric("Toplam", f"{stats['total_ms']} ms")
            t2.metric("Embed", f"{stats['embed_ms']} ms")
            t3.metric("pgvector", f"{stats['vector_ms']} ms", f"Top-{stats['vector_count']}")
            fts_tag = f"{stats['fts_count']} (GIN)" if stats.get("indexed_tsv") else f"{stats['fts_count']} (canlı)"
            t4.metric("PG FTS", f"{stats['fts_ms']} ms", fts_tag)
            t5.metric("Rerank", f"{stats['rerank_ms']} ms")
            t6.metric("Min-Max RSF", f"α={stats['alpha']:.2f}", stats["search_mode"])

            if stats["fts_count"] == 0:
                st.warning("Bu sorguda PostgreSQL FTS 0 sonuç döndürdü!")

            if res_df.empty:
                st.info("Filtrelere uyan ürün bulunamadı.")
            else:
                selected_ids = []
                for _, row in res_df.head(top_k).iterrows():
                    with st.container(border=True):
                        c_img, c_info, c_check = st.columns([1.0, 4.4, 1.1])
                        with c_img:
                            if row["images_list"]:
                                st.image(row["images_list"][0], width="stretch")
                        with c_info:
                            st.markdown(f"**#{int(row['rank_final'])} — {row['name']}**")
                            price_txt = f"{row['price']:.2f} {row['currency']}" if pd.notna(row["price"]) and row["price"] is not None else "-"
                            st.caption(
                                f"ID: `{row['product_id']}` | {row['gender'] or '-'} | {row['category_path']} | "
                                f"Renk: **{row['color'] or '-'}** | Fiyat: **{price_txt}**"
                            )
                            m1, m2, m3, m4 = st.columns(4)
                            rr_txt = f"{row['rerank_score']:.4f}" if pd.notna(row["rerank_score"]) else "-"
                            m1.metric("Rerank", rr_txt, f"1. Aşama #{int(row['rank_stage1'])}")
                            m2.metric("1. Aşama", f"{row['final_score']:.4f}")
                            vec_txt = f"{row['emb_sim']:.3f}" if pd.notna(row["emb_sim"]) else "-"
                            vec_rank = f"#{int(row['rank_emb'])}" if pd.notna(row["rank_emb"]) else "-"
                            m3.metric("pgvector", vec_txt, vec_rank)
                            fts_rank = f"#{int(row['rank_fts'])}" if pd.notna(row["rank_fts"]) else "0"
                            m4.metric("PG FTS", f"{row['fts_score']:.3f}", fts_rank)
                        with c_check:
                            if st.checkbox("Doğru ürün", key=f"free_{row['product_id']}_{last_q[:20]}"):
                                selected_ids.append(row["product_id"])

                if st.button("💾 Serbest Sorguyu Golden Set'e Kaydet", type="primary"):
                    if not selected_ids:
                        st.warning("En az 1 doğru ürün işaretlemelisin.")
                    else:
                        item = {
                            "query": last_q,
                            "bucket": "genel",
                            "gender": gender_val,
                            "category": category_val,
                            "colors": f_colors or None,
                            "size": size_val,
                            "min_price": min_p_val,
                            "max_price": max_p_val,
                            "filter_kids": f_kids,
                        }
                        existing = [g for g in golden if str(g["query"]).strip() != last_q]
                        existing.append(_build_golden_entry(item, selected_ids))
                        _save_json_list(GOLDEN_PATH, existing)
                        st.session_state.pop("precomputed_golden", None)
                        st.success(f"Kaydedildi! `{last_q}` → {selected_ids}")
                        st.rerun()

    # ---------------- TAB 3: Catalog Browser ----------------
    with tab_catalog:
        c1, c2 = st.columns([2, 2])
        cat_filter = c1.selectbox("Kategori Filtresi", ["Tümü", *sorted(df["category_path"].unique().tolist())])
        text_filter = c2.text_input("İsim / Açıklama içinde ara", "")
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
                        st.image(row["images_list"][0], width="stretch")
                    st.markdown(f"**{row['name']}**")
                    st.caption(f"ID: `{row['product_id']}` | {row['color']} | {row['price']} {row['currency']}")
                    st.caption(row["category_path"])

    # ---------------- TAB 4: Minimalist Stage-1 Evaluation Dashboard ----------------
    with tab_eval:
        render_eval_dashboard(
            golden,
            df_by_id,
            db_cfg,
            active_retrieval_url,
            GOLDEN_PATH,
            _save_json_list,
        )


if __name__ == "__main__":
    main()
