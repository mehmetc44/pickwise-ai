"""Streamlit control panel for the 3-stage CSV-first Catalog Ingestor pipeline."""

from __future__ import annotations

import csv
import json
import math
import time
from pathlib import Path
from typing import Any

import httpx
import pandas as pd
import streamlit as st

from app.config import (
    CATEGORY_WEIGHTS,
    DEFAULT_EMBEDDINGS_CSV,
    DEFAULT_MODELS_CSV,
    DEFAULT_VARIANTS_CSV,
    settings,
)
from app.db_sync import (
    fetch_existing_product_ids,
    get_db_stats,
    query_db_products,
    update_database,
)
from app.embedder import embed_csv_models, load_csv_embeddings
from app.job_runner import JobRunner
from app.scraper import run_scrape
from app.text_builder import build_embedding_text, compute_content_hash

csv.field_size_limit(10 * 1024 * 1024)

st.set_page_config(
    page_title="PickWise — Catalog Ingestor",
    page_icon="🛍️",
    layout="wide",
)


@st.cache_resource
def get_job_runner() -> JobRunner:
    return JobRunner()


def _check_retrieval_online(base_url: str) -> tuple[bool, str]:
    try:
        resp = httpx.get(f"{base_url.rstrip('/')}/health", timeout=2.5)
        if resp.status_code == 200:
            return True, "Çevrimiçi"
        return False, f"Hazır değil ({resp.status_code})"
    except Exception:
        return False, "Kapalı"


def _load_csv_summary() -> dict[str, Any]:
    models_mtime = DEFAULT_MODELS_CSV.stat().st_mtime_ns if DEFAULT_MODELS_CSV.exists() else 0
    variants_mtime = DEFAULT_VARIANTS_CSV.stat().st_mtime_ns if DEFAULT_VARIANTS_CSV.exists() else 0
    emb_mtime = DEFAULT_EMBEDDINGS_CSV.stat().st_mtime_ns if DEFAULT_EMBEDDINGS_CSV.exists() else 0

    models_rows = _read_csv_cached(str(DEFAULT_MODELS_CSV), models_mtime)
    variants_rows = _read_csv_cached(str(DEFAULT_VARIANTS_CSV), variants_mtime)
    emb_map = _read_embeddings_meta_cached(str(DEFAULT_EMBEDDINGS_CSV), emb_mtime)

    up_to_date = 0
    for r in models_rows:
        mgid = (r.get("model_group_id") or "").strip()
        if not mgid:
            continue
        c_hash = compute_content_hash(build_embedding_text(r))
        if emb_map.get(mgid) == c_hash:
            up_to_date += 1

    return {
        "models_count": len(models_rows),
        "variants_count": len(variants_rows),
        "embeddings_total": len(emb_map),
        "embeddings_up_to_date": up_to_date,
        "embeddings_pending": max(0, len(models_rows) - up_to_date),
        "models_rows": models_rows,
        "variants_rows": variants_rows,
        "emb_map": emb_map,
    }


@st.cache_data(show_spinner=False)
def _read_csv_cached(path_str: str, mtime_ns: int) -> list[dict[str, str]]:
    _ = mtime_ns
    path = Path(path_str)
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


@st.cache_data(show_spinner=False)
def _read_embeddings_meta_cached(path_str: str, mtime_ns: int) -> dict[str, str]:
    _ = mtime_ns
    path = Path(path_str)
    if not path.exists():
        return {}
    meta: dict[str, str] = {}
    with path.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            mgid = (row.get("model_group_id") or "").strip()
            c_hash = (row.get("content_hash") or "").strip()
            if mgid and c_hash and (row.get("embedding") or "").strip():
                meta[mgid] = c_hash
    return meta


def _safe_first_image(raw_json: str | None) -> str:
    if not raw_json:
        return ""
    try:
        data = json.loads(raw_json)
        if isinstance(data, list) and data:
            first = data[0]
            if isinstance(first, str):
                return first
            if isinstance(first, dict) and first.get("images"):
                return str(first["images"][0])
    except Exception:
        pass
    return ""


def _safe_colors(raw_json: str | None) -> str:
    if not raw_json:
        return ""
    try:
        data = json.loads(raw_json)
        if isinstance(data, list):
            return ", ".join(str(x) for x in data if x)
    except Exception:
        pass
    return raw_json


def _render_job_monitor(runner: JobRunner) -> None:
    @st.fragment(run_every=1)
    def _monitor() -> None:
        snap = runner.snapshot()
        status = snap["status"]
        if status == "idle":
            return

        name_labels = {
            "scrape": "🕷️ Koton Scraping → CSV",
            "embed_csv": "🧠 CSV Embedding Oluşturma",
            "sync_db": "🗄️ PostgreSQL Aktarımı",
        }
        title = name_labels.get(snap["name"], snap["name"])
        started = snap.get("started_at")
        end_ts = snap.get("finished_at") or time.time()
        elapsed = int(end_ts - started) if started else 0

        if snap["running"]:
            with st.container(border=True):
                c1, c2 = st.columns([5, 1])
                c1.markdown(f"**Aktif İşlem:** {title}  •  `{elapsed} sn`")
                if c2.button("⏹ Durdur", type="secondary", width="stretch", key="stop_active_job"):
                    runner.stop()

                total = snap.get("total") or 0
                current = snap.get("current") or 0
                if total > 0:
                    ratio = min(1.0, max(0.0, current / total))
                    st.progress(ratio, text=f"{current} / {total} — {snap['message']}")
                else:
                    st.info(snap["message"] or "Çalışıyor...")

                if snap["logs"]:
                    with st.expander("Canlı Loglar", expanded=False):
                        st.code("\n".join(snap["logs"][-20:]), language="text")
        elif status == "done":
            st.success(f"✅ {title} tamamlandı ({elapsed} sn). Sonuç: {snap.get('result') or ''}")
        elif status == "stopped":
            st.warning(f"⏹ {title} kullanıcı tarafından durduruldu ve mevcut veriler kaydedildi ({elapsed} sn).")
        elif status == "error":
            st.error(f"❌ {title} hata verdi: {snap.get('error')}")

    _monitor()


def main() -> None:
    runner = get_job_runner()
    st.title("🛍️ PickWise — Catalog Ingestor")
    st.caption(
        "3 Aşamalı CSV-Öncelikli Hat: **1. Scrape → CSV**  →  **2. Embedding Oluştur → CSV**  →  **3. DB'ye Aktar (PostgreSQL + pgvector)**"
    )

    csv_summary = _load_csv_summary()
    retrieval_ok, retrieval_label = _check_retrieval_online(settings.retrieval_api_url)

    db_stats: dict[str, Any] | None = None
    db_error: str | None = None
    try:
        db_stats = get_db_stats()
    except Exception as exc:
        db_error = str(exc)

    # Top KPI Strip
    k1, k2, k3, k4, k5, k6 = st.columns(6)
    k1.metric("CSV Modeller", csv_summary["models_count"])
    k2.metric("CSV Varyantlar", csv_summary["variants_count"])
    k3.metric(
        "CSV Embeddings",
        f"{csv_summary['embeddings_up_to_date']} / {csv_summary['models_count']}",
        delta=f"{csv_summary['embeddings_pending']} bekliyor" if csv_summary["embeddings_pending"] else "tamam",
        delta_color="off" if csv_summary["embeddings_pending"] == 0 else "normal",
    )
    k4.metric("DB Modeller", db_stats["total_models"] if db_stats else "—")
    k5.metric("DB Varyantlar", db_stats["total_variants"] if db_stats else "—")
    k6.metric("Retrieval.API", "🟢" if retrieval_ok else "🔴", delta=retrieval_label, delta_color="off")

    if db_error:
        st.warning(f"PostgreSQL bağlantısı kurulamadı (CSV işlemleri yine çalışır): `{db_error}`")

    _render_job_monitor(runner)

    tab_pipeline, tab_csv, tab_csv_stats, tab_db, tab_db_stats = st.tabs([
        "🚀 Pipeline",
        "📄 CSV Ürünleri",
        "📊 CSV İstatistikleri",
        "🗄️ DB Ürünleri (PostgreSQL)",
        "📈 DB İstatistikleri",
    ])

    is_running = runner.snapshot()["running"]

    # ------------------------------------------------------------------
    # TAB 1: 3-STAGE PIPELINE CONTROLS
    # ------------------------------------------------------------------
    with tab_pipeline:
        col1, col2, col3 = st.columns(3)

        # Stage 1: Scraping -> CSV
        with col1:
            with st.container(border=True):
                st.subheader("1️⃣ Scrape → CSV")
                st.caption("Koton'dan ürünleri ve tüm renk/beden varyantlarını `data/*.csv` içine çeker (URL slug renk kurtarma aktif).")

                target_models = st.number_input("Hedef Tekil Model", min_value=10, max_value=20000, value=1000, step=100)
                c_w, c_d = st.columns(2)
                workers = c_w.number_input("Worker Sayısı", min_value=1, max_value=10, value=4, step=1)
                delay = c_d.number_input("Gecikme (sn)", min_value=0.05, max_value=2.0, value=0.35, step=0.05)

                source_label = st.radio(
                    "Kaynak",
                    options=["Sitemap (Hızlı — Önerilen)", "Kategoriler (Ağırlıklı)"],
                    horizontal=True,
                    key="scrape_source",
                )
                use_sitemap = source_label.startswith("Sitemap")

                selected_cats: list[str] = []
                url_keywords_raw = ""
                refresh_sitemap = False
                if use_sitemap:
                    url_keywords_raw = st.text_input(
                        "URL Kelime Filtresi (isteğe bağlı, virgülle; ör. gomlek, pantolon, ceket)",
                        key="sitemap_keywords",
                    )
                    refresh_sitemap = st.checkbox("Sitemap önbelleğini yenile", value=False, key="refresh_sitemap")
                else:
                    selected_cats = st.multiselect(
                        "Kategori Filtresi (boş = tüm 118 kategori)",
                        options=sorted(CATEGORY_WEIGHTS.keys()),
                    )
                resume_csv = st.checkbox("Kaldığı yerden devam et (CSV resume)", value=True)
                seed_from_db = st.checkbox("DB'deki mevcut ürünleri atla", value=True, disabled=db_stats is None)

                if st.button("🕷️ Scraping Başlat", type="primary", width="stretch", disabled=is_running):
                    cats = selected_cats or None
                    no_resume = not resume_csv
                    t_models = int(target_models)
                    n_workers = int(workers)
                    d_sec = float(delay)
                    do_seed = bool(seed_from_db and db_stats is not None)
                    src_mode = "sitemap" if use_sitemap else "categories"
                    kws = [k.strip() for k in url_keywords_raw.split(",") if k.strip()] or None
                    do_refresh_sm = bool(refresh_sitemap)

                    def _scrape_task(stop_ev, report):
                        extra_seen = fetch_existing_product_ids() if do_seed else None
                        rows, models = run_scrape(
                            target_models=t_models,
                            categories=cats,
                            workers=n_workers,
                            delay=d_sec,
                            no_resume=no_resume,
                            extra_seen_ids=extra_seen,
                            stop_event=stop_ev,
                            on_progress=report,
                            use_console_progress=False,
                            source=src_mode,
                            url_keywords=kws,
                            refresh_sitemap=do_refresh_sm,
                        )
                        return f"{len(rows)} varyant | {len(models)} tekil model"

                    runner.start("scrape", _scrape_task)
                    st.rerun()

        # Stage 2: CSV Embedding -> koton_embeddings.csv
        with col2:
            with st.container(border=True):
                st.subheader("2️⃣ Embedding Oluştur → CSV")
                st.caption("`koton_models.csv` içindeki ürünlerin vektörlerini `Retrieval.API` üzerinden üretip `koton_embeddings.csv` dosyasına yazar.")

                retrieval_url = st.text_input("Retrieval.API URL", value=settings.retrieval_api_url)
                batch_size = st.number_input("Batch Boyutu", min_value=8, max_value=64, value=settings.embed_batch_size, step=8)
                force_embed = st.checkbox("Tümünü yeniden üret (force)", value=False)

                st.info(
                    f"Güncel embedding: **{csv_summary['embeddings_up_to_date']}**  •  "
                    f"Bekleyen: **{csv_summary['embeddings_pending']}**"
                )

                can_embed = (not is_running) and csv_summary["models_count"] > 0
                if st.button("🧠 Embedding Oluştur (CSV)", type="primary", width="stretch", disabled=not can_embed):
                    url_val = retrieval_url.strip()
                    b_size = int(batch_size)
                    f_all = bool(force_embed)

                    def _embed_task(stop_ev, report):
                        res = embed_csv_models(
                            models_csv=DEFAULT_MODELS_CSV,
                            embeddings_csv=DEFAULT_EMBEDDINGS_CSV,
                            batch_size=b_size,
                            retrieval_api_url=url_val,
                            force_all=f_all,
                            stop_event=stop_ev,
                            on_progress=report,
                            use_console_progress=False,
                        )
                        return f"{res['embedded']} yeni üretildi, {res['skipped']} atlandı"

                    runner.start("embed_csv", _embed_task)
                    st.rerun()

        # Stage 3: Sync CSV + Embeddings -> PostgreSQL
        with col3:
            with st.container(border=True):
                st.subheader("3️⃣ DB'ye Aktar (PostgreSQL)")
                st.caption("`koton_models.csv`, `koton_products.csv` ve varsa `koton_embeddings.csv` verilerini tek seferde PostgreSQL'e UPSERT eder.")

                st.markdown(
                    f"- Modeller: **{csv_summary['models_count']}**\n"
                    f"- Varyantlar: **{csv_summary['variants_count']}**\n"
                    f"- Hazır Embedding: **{csv_summary['embeddings_up_to_date']}**\n"
                    f"- Hedef DB: `{settings.db_host}:{settings.db_port}/{settings.db_name}`"
                )

                can_sync = (not is_running) and db_stats is not None and csv_summary["models_count"] > 0
                if st.button("🗄️ DB'ye Aktar", type="primary", width="stretch", disabled=not can_sync):
                    def _sync_task(_stop_ev, report):
                        report(0, 1, "CSV ve embedding verileri PostgreSQL'e aktarılıyor...")
                        res = update_database(
                            models_csv=DEFAULT_MODELS_CSV,
                            variants_csv=DEFAULT_VARIANTS_CSV,
                            embeddings_csv=DEFAULT_EMBEDDINGS_CSV,
                        )
                        report(1, 1, "Aktarım tamamlandı.")
                        return (
                            f"{res['models_upserted']} model | {res['variants_upserted']} varyant | "
                            f"{res['embeddings_applied']} embedding uygulandı | "
                            f"{res['pending_embeddings']} eksik embedding"
                        )

                    runner.start("sync_db", _sync_task)
                    st.rerun()

        st.divider()
        st.caption(
            f"Dosya konumları: `{DEFAULT_VARIANTS_CSV.name}` • `{DEFAULT_MODELS_CSV.name}` • `{DEFAULT_EMBEDDINGS_CSV.name}` (`catalog-ingestor/data/`)"
        )

    # ------------------------------------------------------------------
    # TAB 2: CSV PRODUCTS EXPLORER
    # ------------------------------------------------------------------
    with tab_csv:
        if not csv_summary["models_rows"]:
            st.info("Henüz scrape edilmiş CSV verisi yok. **Pipeline** sekmesinden `Scraping Başlat` butonuna tıkla.")
        else:
            f1, f2, f3, f4, f5 = st.columns([3, 1.2, 1.2, 1.3, 1])
            csv_search = f1.text_input("Ara (ad, ID, kategori)", key="csv_search")
            all_genders = sorted({r.get("gender", "") for r in csv_summary["models_rows"] if r.get("gender")})
            csv_gender = f2.selectbox("Cinsiyet", ["Tümü", *all_genders], key="csv_gender")

            all_colors_set: set[str] = set()
            for r in csv_summary["models_rows"]:
                for c in _safe_colors(r.get("colors")).split(","):
                    if c.strip():
                        all_colors_set.add(c.strip())
            csv_color = f3.selectbox("Renk", ["Tümü", *sorted(all_colors_set)], key="csv_color")
            csv_emb_filter = f4.selectbox("Embedding", ["Tümü", "Hazır", "Bekliyor"], key="csv_emb_filter")
            csv_page_size = f5.selectbox("Sayfa", [25, 50, 100], key="csv_page_size")

            filtered_models: list[dict[str, Any]] = []
            q = csv_search.strip().lower()
            for r in csv_summary["models_rows"]:
                mgid = (r.get("model_group_id") or "").strip()
                c_hash = compute_content_hash(build_embedding_text(r))
                has_emb = csv_summary["emb_map"].get(mgid) == c_hash
                colors_str = _safe_colors(r.get("colors"))

                if csv_gender != "Tümü" and r.get("gender") != csv_gender:
                    continue
                if csv_color != "Tümü" and csv_color not in [x.strip() for x in colors_str.split(",")]:
                    continue
                if csv_emb_filter == "Hazır" and not has_emb:
                    continue
                if csv_emb_filter == "Bekliyor" and has_emb:
                    continue
                if q:
                    hay = f"{r.get('name', '')} {mgid} {r.get('representative_product_id', '')} {r.get('category_path', '')}".lower()
                    if q not in hay:
                        continue

                filtered_models.append({
                    "Görsel": _safe_first_image(r.get("color_options")),
                    "Product ID": r.get("representative_product_id", ""),
                    "Model ID": mgid,
                    "Ürün Adı": r.get("name", ""),
                    "Cinsiyet": r.get("gender", ""),
                    "Kategori": r.get("category_path", ""),
                    "Renkler": colors_str,
                    "Varyant": int(r.get("variant_count") or 0),
                    "Embedding": "✅ Hazır" if has_emb else "⏳ Bekliyor",
                })

            total_pages = max(1, math.ceil(len(filtered_models) / csv_page_size))
            csv_page = st.number_input(
                f"Sayfa (Toplam {len(filtered_models)} model / {total_pages} sayfa)",
                min_value=1,
                max_value=total_pages,
                value=1,
                key="csv_page",
            )
            start = (csv_page - 1) * csv_page_size
            df_csv = pd.DataFrame(filtered_models[start : start + csv_page_size])

            st.dataframe(
                df_csv,
                width="stretch",
                hide_index=True,
                column_config={
                    "Görsel": st.column_config.ImageColumn("Görsel", width="small"),
                },
            )

            with st.expander(f"Varyantlar ({DEFAULT_VARIANTS_CSV.name} — {csv_summary['variants_count']} satır)"):
                var_query = st.text_input("Varyant filtrele (product_id, model_group_id, renk, ad)", key="csv_var_q")
                vq = var_query.strip().lower()
                var_rows = []
                for v in csv_summary["variants_rows"]:
                    if vq:
                        hay = f"{v.get('product_id', '')} {v.get('model_group_id', '')} {v.get('color', '')} {v.get('name', '')}".lower()
                        if vq not in hay:
                            continue
                    var_rows.append({
                        "Görsel": _safe_first_image(v.get("images")),
                        "Product ID": v.get("product_id", ""),
                        "Model ID": v.get("model_group_id", ""),
                        "Ürün Adı": v.get("name", ""),
                        "Renk": v.get("color", ""),
                        "Fiyat": v.get("price", ""),
                        "Bedenler": v.get("sizes", ""),
                        "Stok": v.get("availability", ""),
                    })
                    if len(var_rows) >= 200:
                        break
                st.dataframe(
                    pd.DataFrame(var_rows),
                    width="stretch",
                    hide_index=True,
                    column_config={"Görsel": st.column_config.ImageColumn("Görsel", width="small")},
                )

    # ------------------------------------------------------------------
    # TAB 3: CSV STATISTICS & CATEGORY DISTRIBUTION
    # ------------------------------------------------------------------
    with tab_csv_stats:
        models_rows = csv_summary["models_rows"]
        variants_rows = csv_summary["variants_rows"]
        if not models_rows:
            st.info("Henüz scrape edilmiş CSV verisi yok. **Pipeline** sekmesinden `Scraping Başlat` butonuna tıkla.")
        else:
            from collections import Counter

            cat_model_counts: Counter[str] = Counter()
            cat_variant_counts: Counter[str] = Counter()
            cat_gender_map: dict[str, str] = {}
            gender_model_counts: Counter[str] = Counter()
            gender_variant_counts: Counter[str] = Counter()
            color_variant_counts: Counter[str] = Counter()

            for r in models_rows:
                cat = (r.get("category_path") or "Bilinmeyen").strip()
                gen = (r.get("gender") or "Bilinmeyen").strip()
                v_cnt = int(r.get("variant_count") or 0)
                cat_model_counts[cat] += 1
                cat_variant_counts[cat] += v_cnt
                cat_gender_map[cat] = gen
                gender_model_counts[gen] += 1
                gender_variant_counts[gen] += v_cnt

            for v in variants_rows:
                col = (v.get("color") or "Bilinmeyen").strip()
                color_variant_counts[col] += 1

            total_m = len(models_rows)
            emb_pct = (csv_summary["embeddings_up_to_date"] / total_m * 100.0) if total_m else 0.0

            sk1, sk2, sk3, sk4, sk5 = st.columns(5)
            sk1.metric("Tekil Model", total_m)
            sk2.metric("Toplam Varyant", len(variants_rows))
            sk3.metric("Benzersiz Kategori", len(cat_model_counts))
            sk4.metric("Benzersiz Renk", len(color_variant_counts))
            sk5.metric("Embedding Oranı", f"%{emb_pct:.1f}")

            st.divider()

            # Category distribution with gender & text filter
            st.subheader("Kategori Dağılımı")
            cf1, cf2 = st.columns([1.2, 3])
            stat_gender = cf1.selectbox(
                "Cinsiyet Filtresi",
                ["Tümü", *sorted(gender_model_counts.keys())],
                key="csv_stat_gender",
            )
            stat_cat_search = cf2.text_input("Kategori ara (örn. Gömlek, Pantolon, Ceket)", key="csv_stat_cat_q")
            sq = stat_cat_search.strip().lower()

            cat_rows = []
            for cat, m_cnt in cat_model_counts.most_common():
                gen = cat_gender_map.get(cat, "Bilinmeyen")
                if stat_gender != "Tümü" and gen != stat_gender:
                    continue
                if sq and sq not in cat.lower():
                    continue
                cat_rows.append({
                    "Kategori": cat,
                    "Cinsiyet": gen,
                    "Model": m_cnt,
                    "Varyant": cat_variant_counts[cat],
                    "Oran (%)": round(m_cnt / total_m * 100.0, 2),
                })

            df_cat = pd.DataFrame(cat_rows)
            if df_cat.empty:
                st.info("Filtreye uyan kategori bulunamadı.")
            else:
                st.caption(f"Toplam **{len(df_cat)}** kategori gösteriliyor ({int(df_cat['Model'].sum())} model, {int(df_cat['Varyant'].sum())} varyant).")
                top_chart = df_cat.head(20).set_index("Kategori")[["Model", "Varyant"]]
                st.bar_chart(top_chart, width="stretch")
                st.dataframe(df_cat, width="stretch", hide_index=True)

            st.divider()

            gc1, gc2 = st.columns(2)
            with gc1:
                st.subheader("Cinsiyet Dağılımı")
                df_gen = pd.DataFrame([
                    {
                        "Cinsiyet": g,
                        "Model": gender_model_counts[g],
                        "Varyant": gender_variant_counts[g],
                        "Oran (%)": round(gender_model_counts[g] / total_m * 100.0, 1),
                    }
                    for g, _ in gender_model_counts.most_common()
                ])
                st.bar_chart(df_gen.set_index("Cinsiyet")[["Model", "Varyant"]], width="stretch")
                st.dataframe(df_gen, width="stretch", hide_index=True)

            with gc2:
                st.subheader("Renk Dağılımı (Varyant Bazlı)")
                total_v = max(1, len(variants_rows))
                df_col = pd.DataFrame([
                    {
                        "Renk": col,
                        "Varyant": cnt,
                        "Oran (%)": round(cnt / total_v * 100.0, 1),
                    }
                    for col, cnt in color_variant_counts.most_common()
                ])
                st.bar_chart(df_col.head(15).set_index("Renk")[["Varyant"]], width="stretch")
                st.dataframe(df_col, width="stretch", hide_index=True)

    # ------------------------------------------------------------------
    # TAB 4: DB PRODUCTS EXPLORER
    # ------------------------------------------------------------------
    with tab_db:
        if db_error or db_stats is None:
            st.error("PostgreSQL veritabanına bağlanılamadı. Container/servisin çalıştığından emin ol.")
        else:
            st.button("🔄 DB Verilerini Yenile", key="refresh_db_btn")

            # Use a lightweight initial query to populate filter options
            meta_probe = query_db_products(page=1, page_size=1)
            d1, d2, d3, d4, d5, d6 = st.columns([2.5, 1, 1.2, 2, 1.2, 1])
            db_search = d1.text_input("Ara (ad, ID, kategori)", key="db_search")
            db_gender = d2.selectbox("Cinsiyet", ["Tümü", *meta_probe["genders"]], key="db_gender")
            db_color = d3.selectbox("Renk", ["Tümü", *meta_probe["colors"]], key="db_color")
            db_cat = d4.selectbox("Kategori", ["Tümü", *meta_probe["categories"]], key="db_cat")
            db_emb = d5.selectbox("Embedding", ["Tümü", "Embedded", "Eksik"], key="db_emb")
            db_page_size = d6.selectbox("Sayfa", [25, 50, 100], key="db_page_size")

            emb_map_param = {"Tümü": "all", "Embedded": "embedded", "Eksik": "missing"}[db_emb]
            total_probe = query_db_products(
                search=db_search,
                gender="" if db_gender == "Tümü" else db_gender,
                color="" if db_color == "Tümü" else db_color,
                category="" if db_cat == "Tümü" else db_cat,
                embedding_filter=emb_map_param,
                page=1,
                page_size=1,
            )["total"]
            db_total_pages = max(1, math.ceil(total_probe / db_page_size))
            db_page = st.number_input(
                f"Sayfa (Toplam {total_probe} model / {db_total_pages} sayfa)",
                min_value=1,
                max_value=db_total_pages,
                value=1,
                key="db_page",
            )

            db_result = query_db_products(
                search=db_search,
                gender="" if db_gender == "Tümü" else db_gender,
                color="" if db_color == "Tümü" else db_color,
                category="" if db_cat == "Tümü" else db_cat,
                embedding_filter=emb_map_param,
                page=int(db_page),
                page_size=int(db_page_size),
            )

            display_rows = [
                {
                    "Görsel": item["image_url"],
                    "Product ID": item["representative_product_id"],
                    "Model ID": item["model_group_id"],
                    "Ürün Adı": item["name"],
                    "Cinsiyet": item["gender"],
                    "Kategori": item["category_path"],
                    "Renkler": item["colors"],
                    "Fiyat": (
                        f"{item['min_price']:.2f} TL"
                        if item["min_price"] is not None and item["min_price"] == item["max_price"]
                        else (
                            f"{item['min_price']:.2f} – {item['max_price']:.2f} TL"
                            if item["min_price"] is not None
                            else "—"
                        )
                    ),
                    "Varyant": item["variant_count"],
                    "Embedding": "✅ Var" if item["has_embedding"] else "⏳ Eksik",
                }
                for item in db_result["items"]
            ]

            st.dataframe(
                pd.DataFrame(display_rows),
                width="stretch",
                hide_index=True,
                column_config={
                    "Görsel": st.column_config.ImageColumn("Görsel", width="small"),
                },
            )

            s1, s2 = st.columns(2)
            with s1:
                st.markdown("**Cinsiyet Dağılımı**")
                st.dataframe(
                    pd.DataFrame(db_stats["genders"], columns=["Cinsiyet", "Model"]),
                    width="stretch",
                    hide_index=True,
                )
            with s2:
                st.markdown("**En Büyük 10 Kategori**")
                st.dataframe(
                    pd.DataFrame(db_stats["top_categories"], columns=["Kategori", "Model"]),
                    width="stretch",
                    hide_index=True,
                )

    # ------------------------------------------------------------------
    # TAB 5: DB STATISTICS & CATEGORY DISTRIBUTION
    # ------------------------------------------------------------------
    with tab_db_stats:
        if db_error or db_stats is None:
            st.error("PostgreSQL veritabanına bağlanılamadı. Container/servisin çalıştığından emin ol.")
        elif db_stats["total_models"] == 0:
            st.info("Veritabanında henüz ürün yok.")
        else:
            st.button("🔄 İstatistikleri Yenile", key="refresh_db_stats_btn")
            total_m = db_stats["total_models"]
            total_v = max(1, db_stats["total_variants"])
            emb_pct = (db_stats["embedded_models"] / total_m * 100.0) if total_m else 0.0

            dk1, dk2, dk3, dk4, dk5 = st.columns(5)
            dk1.metric("Tekil Model", total_m)
            dk2.metric("Toplam Varyant", db_stats["total_variants"])
            dk3.metric("Benzersiz Kategori", len(db_stats["all_categories"]))
            dk4.metric("Benzersiz Renk", db_stats["distinct_colors"])
            dk5.metric("Embedding Oranı", f"%{emb_pct:.1f}")

            st.divider()

            st.subheader("Kategori Dağılımı (PostgreSQL)")
            df1, df2 = st.columns([1.2, 3])
            db_stat_genders = sorted({g for _, g, _, _ in db_stats["all_categories"]})
            db_stat_gender = df1.selectbox(
                "Cinsiyet Filtresi",
                ["Tümü", *db_stat_genders],
                key="db_stat_gender",
            )
            db_stat_cat_search = df2.text_input(
                "Kategori ara (örn. Gömlek, Pantolon, Ceket)",
                key="db_stat_cat_q",
            )
            dq = db_stat_cat_search.strip().lower()

            db_cat_rows = []
            for cat, gen, m_cnt, v_cnt in db_stats["all_categories"]:
                if db_stat_gender != "Tümü" and gen != db_stat_gender:
                    continue
                if dq and dq not in cat.lower():
                    continue
                db_cat_rows.append({
                    "Kategori": cat,
                    "Cinsiyet": gen,
                    "Model": m_cnt,
                    "Varyant": v_cnt,
                    "Oran (%)": round(m_cnt / total_m * 100.0, 2),
                })

            df_db_cat = pd.DataFrame(db_cat_rows)
            if df_db_cat.empty:
                st.info("Filtreye uyan kategori bulunamadı.")
            else:
                st.caption(
                    f"Toplam **{len(df_db_cat)}** kategori gösteriliyor "
                    f"({int(df_db_cat['Model'].sum())} model, {int(df_db_cat['Varyant'].sum())} varyant)."
                )
                st.bar_chart(df_db_cat.head(20).set_index("Kategori")[["Model", "Varyant"]], width="stretch")
                st.dataframe(df_db_cat, width="stretch", hide_index=True)

            st.divider()

            dg1, dg2 = st.columns(2)
            with dg1:
                st.subheader("Cinsiyet Dağılımı")
                df_db_gen = pd.DataFrame([
                    {
                        "Cinsiyet": g,
                        "Model": m_cnt,
                        "Varyant": v_cnt,
                        "Oran (%)": round(m_cnt / total_m * 100.0, 1),
                    }
                    for g, m_cnt, v_cnt in db_stats["gender_variants"]
                ])
                st.bar_chart(df_db_gen.set_index("Cinsiyet")[["Model", "Varyant"]], width="stretch")
                st.dataframe(df_db_gen, width="stretch", hide_index=True)

            with dg2:
                st.subheader("Renk Dağılımı (Varyant Bazlı)")
                df_db_col = pd.DataFrame([
                    {
                        "Renk": col,
                        "Varyant": cnt,
                        "Oran (%)": round(cnt / total_v * 100.0, 1),
                    }
                    for col, cnt in db_stats["colors_dist"]
                ])
                st.bar_chart(df_db_col.head(15).set_index("Renk")[["Varyant"]], width="stretch")
                st.dataframe(df_db_col, width="stretch", hide_index=True)


if __name__ == "__main__":
    main()

