"""Side-by-side A/B comparison tab (open by default, optional blind mode)."""

from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from core.blind_ab import (
    AB_PAIR_PRESETS,
    build_ab_items,
    clear_ab_votes,
    load_ab_votes,
    run_live_ab_query,
    save_ab_vote,
    summarize_ab_votes,
)
from core.rerank_eval import (
    build_stage1_specs,
    collect_stage1_rankings,
    load_rerank_cache,
)


def _render_blind_column(
    title: str,
    top5_ids: list[str],
    other_top5_ids: list[str],
    df_by_id: dict[str, dict[str, Any]],
    *,
    stage1_rank_map: dict[str, int] | None = None,
    rerank_scores: dict[str, float] | None = None,
    show_scores: bool = False,
) -> None:
    """Render a Top-5 product column (anonymous in blind mode, with rank/score details in open mode)."""
    st.markdown(f"#### {title}")
    other_rank_map = {str(mid): idx + 1 for idx, mid in enumerate(other_top5_ids)}
    if not top5_ids:
        st.info("Bu listede sonuç yok.")
        return

    for rank_idx, mgid in enumerate(top5_ids, 1):
        sm = str(mgid)
        row = df_by_id.get(sm)
        with st.container(border=True):
            if row is None:
                st.markdown(f"**#{rank_idx} — `{sm}`**")
                continue
            c_img, c_info = st.columns([1.0, 3.6])
            with c_img:
                imgs = row.get("images_list") or []
                if imgs:
                    st.image(imgs[0], width="stretch")
            with c_info:
                other_rank = other_rank_map.get(sm)
                badge = f"↔️ Diğerinde #{other_rank}" if other_rank is not None else "🆕 Sadece bu listede"
                st.markdown(f"**#{rank_idx} — {row.get('name') or '-'}**")
                st.caption(badge)
                if show_scores:
                    score_parts: list[str] = []
                    if stage1_rank_map and sm in stage1_rank_map:
                        score_parts.append(f"1. Aşama: **#{stage1_rank_map[sm]}**")
                    if rerank_scores and sm in rerank_scores:
                        score_parts.append(f"Rerank: **`{rerank_scores[sm]:.4f}`**")
                    if score_parts:
                        st.caption(" · ".join(score_parts))
                price_val = row.get("price")
                price_txt = f"{price_val:.2f} {row.get('currency') or 'TRY'}" if pd.notna(price_val) and price_val is not None else "-"
                st.caption(
                    f"{row.get('gender') or '-'} | {row.get('category_path') or '-'} | "
                    f"Renk: **{row.get('color') or '-'}** | **{price_txt}**"
                )
                if row.get("fabric"):
                    st.caption(f"Kumaş: {row['fabric']}")


def render_ab_tab(
    records: list[dict[str, Any]],
    df_by_id: dict[str, dict[str, Any]],
    db_cfg: dict[str, Any],
    retrieval_url: str,
) -> None:
    """Render side-by-side A/B comparison (open by default with scores/ranks, optional blind mode)."""
    st.caption(
        "Yan Yana A/B Kıyaslama: İki yöntemin ilk 5 ürününü yan yana getirip hangi ürünleri öne çıkardığını, "
        "1. aşama sıralarını ve Rerank skorlarını gözünle karşılaştır. İstersen sağdan **Kör Mod**'u açıp isimleri gizleyebilirsin."
    )

    cv_results = (st.session_state.get("all_comp_res") or {}).get("cv_results")
    stage1_specs = build_stage1_specs(cv_results)
    stage1_rankings = collect_stage1_rankings(records, stage1_specs)
    rerank_cache = load_rerank_cache()
    query_to_rec_idx = {str(rec["query"]).strip(): i for i, rec in enumerate(records)}

    c_pair, c_topn, c_diff, c_blind = st.columns([2.4, 0.9, 1.4, 1.4], vertical_alignment="bottom")
    pair_keys = list(AB_PAIR_PRESETS.keys())
    pair_key = c_pair.selectbox(
        "Kıyaslama Çifti",
        options=pair_keys,
        format_func=lambda k: AB_PAIR_PRESETS[k]["title"],
        key="ab_pair_key",
    )
    preset = AB_PAIR_PRESETS[pair_key]
    top_n_opts = [16, 20, 32, 50]
    selected_top_n = int(
        c_topn.selectbox(
            "Rerank Top-N",
            options=top_n_opts,
            index=top_n_opts.index(32),
            disabled=not preset["uses_reranker"],
            key="ab_top_n",
        )
    )
    eff_top_n = selected_top_n if preset["uses_reranker"] else 0
    only_different = c_diff.checkbox("Sadece Top-5 farklı olanlar", value=True, key="ab_only_diff")
    blind_mode = c_blind.checkbox("🙈 Kör Mod (İsimleri Gizle)", value=False, key="ab_blind_mode")

    if preset["uses_reranker"] and not (rerank_cache.get("scores") or {}):
        st.info(
            "Reranker skorları henüz önbellekte yok. Önce **🎯 2. Aşama (Reranker)** sekmesinde skorları "
            "hesapla veya üstten **`Weighted RRF vs Min-Max RSF (Reranker Yok)`** çiftini seç."
        )
        return

    cached_items = build_ab_items(
        records,
        stage1_rankings,
        rerank_cache,
        pair_key=pair_key,
        top_n=eff_top_n,
        only_different=only_different,
        seed=42,
    )
    live_items = [
        it
        for it in st.session_state.get("blind_ab_live_items", [])
        if it.get("pair_key") == pair_key and int(it.get("top_n", 0)) == eff_top_n
    ]
    ab_items = [*live_items, *cached_items]

    # Live unseen query expander (always accessible even if cached_items is empty)
    with st.expander("➕ Yeni (Görülmemiş) Sorguyla Canlı A/B Kıyasla", expanded=False):
        lc1, lc2, lc3, lc4 = st.columns([3.0, 1.2, 1.3, 1.5], vertical_alignment="bottom")
        live_q = lc1.text_input("Yeni sorgu", placeholder="Örn: oversize kışlık yün kaban", key="ab_live_q")
        live_gender = lc2.selectbox("Cinsiyet", ["Tümü", "Kadın", "Erkek"], key="ab_live_gender")
        live_no_kids = lc3.checkbox("Çocuk/Bebek ele", value=False, key="ab_live_no_kids")
        live_btn = lc4.button("🔎 Canlı A/B Getir", type="primary", width="stretch", key="ab_live_btn")
        if live_btn:
            if not live_q.strip():
                st.warning("Bir sorgu yaz.")
            else:
                with st.spinner("Canlı pgvector + PG FTS (+ Reranker) çalışıyor..."):
                    try:
                        new_item = run_live_ab_query(
                            live_q.strip(),
                            df_by_id,
                            db_cfg,
                            retrieval_url,
                            stage1_specs,
                            pair_key=pair_key,
                            top_n=eff_top_n,
                            gender=None if live_gender == "Tümü" else live_gender,
                            filter_kids=live_no_kids,
                            seed=42,
                        )
                        all_live = [
                            x
                            for x in st.session_state.get("blind_ab_live_items", [])
                            if x["item_id"] != new_item["item_id"]
                        ]
                        all_live.insert(0, new_item)
                        st.session_state["blind_ab_live_items"] = all_live
                        st.session_state["ab_next_id"] = new_item["item_id"]
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Canlı A/B hatası: {exc}")

    if not ab_items:
        st.info("Bu ayarlarda karşılaştırılacak farklı sorgu bulunamadı. `Sadece Top-5 farklı olanlar` filtresini kaldırabilir veya canlı sorgu ekleyebilirsin.")
        return

    all_votes = load_ab_votes()
    voted_by_query = {
        str(v.get("query", "")).strip(): v
        for v in all_votes
        if v.get("pair_key") == pair_key and int(v.get("top_n", 0)) == eff_top_n
    }
    voted_count = sum(1 for it in ab_items if it["query"] in voted_by_query)
    st.progress(
        voted_count / max(1, len(ab_items)),
        text=f"Oylanan: {voted_count} / {len(ab_items)} sorgu",
    )

    options = [it["item_id"] for it in ab_items]
    id_to_item = {it["item_id"]: it for it in ab_items}
    pending_next = st.session_state.pop("ab_next_id", None)
    if pending_next in options:
        st.session_state["ab_selected_id"] = pending_next
    elif st.session_state.get("ab_selected_id") not in options:
        st.session_state["ab_selected_id"] = options[0]

    selected_id = st.selectbox(
        "Sorgu Seç",
        options=options,
        key="ab_selected_id",
        format_func=lambda iid: (
            f"{'✅' if id_to_item[iid]['query'] in voted_by_query else '⬜'} "
            f"[{id_to_item[iid]['bucket']}] {id_to_item[iid]['query']} "
            f"(Top-5'te {id_to_item[iid]['diff_items']} farklı)"
        ),
    )
    active_item = id_to_item[selected_id]
    existing_vote = voted_by_query.get(active_item["query"])

    id_to_label = {
        preset["a_id"]: preset["a_label"],
        preset["b_id"]: preset["b_label"],
        "tie": "Eşit",
    }

    st.markdown(f"### `{active_item['query']}`")
    vote_state_txt = ""
    if existing_vote:
        if blind_mode:
            lbl_map = {"left": "Liste A", "right": "Liste B", "tie": "Eşit"}
            vote_state_txt = f" · Kayıtlı oy: **`{lbl_map.get(existing_vote.get('choice', ''), '-')}`**"
        else:
            vote_state_txt = f" · Kayıtlı oy: **`{id_to_label.get(existing_vote.get('winner_method', ''), '-')}`**"
    st.caption(
        f"Kova: **`{active_item['bucket']}`** · Top-5'te **`{active_item['diff_items']}`** ürün farklı"
        + vote_state_txt
    )

    # Determine column ordering, labels, and optional Stage-1/Rerank score maps
    item_a_is_left = active_item["left_method"] == preset["a_id"]
    if blind_mode:
        disp_left_title = "Liste A (Sol)"
        disp_right_title = "Liste B (Sağ)"
        disp_left_top5 = active_item["left_top5"]
        disp_right_top5 = active_item["right_top5"]
        left_rank_map = right_rank_map = None
        left_rr_scores = right_rr_scores = None
        left_btn_label = "👈 Liste A Daha İyi"
        right_btn_label = "👉 Liste B Daha İyi"
        left_vote_choice = "left"
        right_vote_choice = "right"
        cur_winner = existing_vote.get("winner_method") if existing_vote else None
        left_is_selected = (existing_vote.get("choice") == "left") if existing_vote else False
        right_is_selected = (existing_vote.get("choice") == "right") if existing_vote else False
    else:
        disp_left_title = f"🔵 {preset['a_label']}"
        disp_right_title = f"🟠 {preset['b_label']}"
        disp_left_top5 = active_item["left_top5"] if item_a_is_left else active_item["right_top5"]
        disp_right_top5 = active_item["right_top5"] if item_a_is_left else active_item["left_top5"]
        rec_idx = query_to_rec_idx.get(active_item["query"]) if not active_item.get("is_live") else None
        if rec_idx is not None:
            left_rank_map = {str(m): idx + 1 for idx, m in enumerate(stage1_rankings[preset["a_spec_key"]][rec_idx])}
            right_rank_map = {str(m): idx + 1 for idx, m in enumerate(stage1_rankings[preset["b_spec_key"]][rec_idx])}
        else:
            left_rank_map = right_rank_map = None
        q_rr = (rerank_cache.get("scores") or {}).get(active_item["query"]) or {}
        left_rr_scores = q_rr if preset["a_use_rerank"] else None
        right_rr_scores = q_rr if preset["b_use_rerank"] else None
        left_btn_label = f"👈 {preset['a_label']} Daha İyi"
        right_btn_label = f"👉 {preset['b_label']} Daha İyi"
        # Map fixed A/B button clicks back to underlying randomized left/right choice
        left_vote_choice = "left" if item_a_is_left else "right"
        right_vote_choice = "right" if item_a_is_left else "left"
        cur_winner = existing_vote.get("winner_method") if existing_vote else None
        left_is_selected = cur_winner == preset["a_id"]
        right_is_selected = cur_winner == preset["b_id"]

    col_left, col_right = st.columns(2)
    with col_left:
        _render_blind_column(
            disp_left_title,
            disp_left_top5,
            disp_right_top5,
            df_by_id,
            stage1_rank_map=left_rank_map,
            rerank_scores=left_rr_scores,
            show_scores=(not blind_mode),
        )
    with col_right:
        _render_blind_column(
            disp_right_title,
            disp_right_top5,
            disp_left_top5,
            df_by_id,
            stage1_rank_map=right_rank_map,
            rerank_scores=right_rr_scores,
            show_scores=(not blind_mode),
        )

    def _next_item_id() -> str:
        cur_idx = options.index(selected_id)
        for nxt in options[cur_idx + 1 :]:
            if id_to_item[nxt]["query"] not in voted_by_query:
                return nxt
        for nxt in options[:cur_idx]:
            if id_to_item[nxt]["query"] not in voted_by_query:
                return nxt
        return options[(cur_idx + 1) % len(options)]

    st.divider()
    vb1, vb2, vb3, vb4 = st.columns([2.4, 1.4, 2.4, 1.1])
    if vb1.button(left_btn_label, type=("primary" if left_is_selected else "secondary"), width="stretch", key=f"ab_vote_left_{selected_id}"):
        save_ab_vote(active_item, left_vote_choice)
        voted_by_query[active_item["query"]] = {"choice": left_vote_choice}
        st.session_state["ab_next_id"] = _next_item_id()
        st.rerun()
    if vb2.button("🤝 Eşit / Fark Yok", type=("primary" if cur_winner == "tie" else "secondary"), width="stretch", key=f"ab_vote_tie_{selected_id}"):
        save_ab_vote(active_item, "tie")
        voted_by_query[active_item["query"]] = {"choice": "tie"}
        st.session_state["ab_next_id"] = _next_item_id()
        st.rerun()
    if vb3.button(right_btn_label, type=("primary" if right_is_selected else "secondary"), width="stretch", key=f"ab_vote_right_{selected_id}"):
        save_ab_vote(active_item, right_vote_choice)
        voted_by_query[active_item["query"]] = {"choice": right_vote_choice}
        st.session_state["ab_next_id"] = _next_item_id()
        st.rerun()
    if vb4.button("⏭️ Atla", width="stretch", key=f"ab_skip_{selected_id}"):
        st.session_state["ab_next_id"] = options[(options.index(selected_id) + 1) % len(options)]
        st.rerun()

    st.divider()
    rc1, rc2 = st.columns([3.2, 1.5], vertical_alignment="center")
    if blind_mode:
        show_summary = rc1.checkbox(
            "🔓 Sonuçları Açıkla (Körlüğü Kaldır)",
            value=False,
            key=f"ab_reveal_{pair_key}_{eff_top_n}",
        )
    else:
        rc1.markdown("### 📊 Güncel Oy Özeti")
        show_summary = True
    if rc2.button("🗑️ Bu Çiftin Oylarını Sıfırla", width="stretch", key=f"ab_clear_{pair_key}_{eff_top_n}"):
        clear_ab_votes(pair_key=pair_key, top_n=eff_top_n)
        st.rerun()

    if show_summary:
        summary = summarize_ab_votes(all_votes, pair_key=pair_key, top_n=eff_top_n)
        if summary["total"] == 0:
            st.info("Bu kıyaslama çifti için henüz kayıtlı oy yok.")
        else:
            k1, k2, k3, k4 = st.columns(4)
            k1.metric("Kazanan", summary["winner_label"])
            k2.metric(summary["a_label"], f"{summary['wins_a']} oy", f"%{summary['win_rate_a']:.1f} (kesin oylar)")
            k3.metric(summary["b_label"], f"{summary['wins_b']} oy", f"%{summary['win_rate_b']:.1f} (kesin oylar)")
            k4.metric("Eşit / p-değeri", f"{summary['ties']} eşit", f"p = {summary['p_value']:.4f}")

            if not summary["bucket_df"].empty:
                st.markdown("**Soru Türüne Göre Oylar**")
                st.dataframe(summary["bucket_df"], width="stretch", hide_index=True)

            st.markdown("**Sorgu Bazlı Sonuçlar**")
            st.dataframe(summary["revealed_df"], width="stretch", hide_index=True)
            st.caption("💾 Oylar kaydedildi: `research/retrieval-eval/results/blind_ab_votes.json`")
