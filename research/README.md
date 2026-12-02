# PickWise AI — Research (Ar-Ge & Değerlendirme)

Bu klasör yalnızca arama kalitesi ölçümleri, model karşılaştırmaları ve görsel-dil modeli (VLM) deneyleri içindir.

## Klasör Yapısı

* **[retrieval-eval/](file:///home/mehmet/Desktop/AgenticCommerce/research/retrieval-eval/explorer_app.py):**
  * `explorer_app.py`: `archive/shared/data/koton_models.csv` üzerinde `Embedding`, `BM25`, `Weighted RRF` ve `Cross-Encoder` (`Trendyol/TY-ecomm-asure-relevance`, `BAAI/bge-reranker-v2-m3`) kıyaslamaları ile `golden_queries.json` (`Recall@10`, `MRR@5`) test arayüzü.
  * Başlatma: `archive/.venv/bin/streamlit run research/retrieval-eval/explorer_app.py`
* **[vision/](file:///home/mehmet/Desktop/AgenticCommerce/research/vision/test_VL.py):**
  * `test_VL.py`: Görsel-Dil Modeli (VLM) ile kıyafet analizi ve görsel arama denemeleri.
