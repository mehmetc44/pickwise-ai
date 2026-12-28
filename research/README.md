# PickWise AI — Research (R&D & Evaluation)

This directory is dedicated to retrieval quality evaluation, model comparisons, and Vision-Language Model (VLM) experiments.

## Folder Structure

- **[retrieval-eval/](retrieval-eval/explorer_app.py):**
  - Modular live PostgreSQL (`catalogdb`) + `Retrieval.API` evaluation workbench (`core/`: `db_search.py`, `metrics.py`, `fusion.py`, `rerank_eval.py`, `blind_ab.py`; `ui/`: `eval_dashboard.py`, `stage1_tabs.py`, `rerank_tab.py`, `ab_tab.py`) with **`explorer_app.py`** as the single Streamlit entrypoint:
    - Live **Min-Max RSF** search (`balanced α=0.55`, `exact α=0.35`, `semantic α=0.75`) + `Cross-Encoder` reranking
    - 51-query 5-Fold CV Stage-1 comparison (`Weighted RRF`, `Min-Max RSF`, `DBSF 3σ`, `CombMNZ` over `PG FTS OR+GIN` & `BM25Okapi`)
    - Stage-2 Cross-Encoder Reranker evaluation with pointwise disk caching & `Top-N` Pareto curves
    - Open side-by-side & optional blind A/B comparison with persistent vote logging (`results/blind_ab_votes.json`)
  - Launch from repo root:
    ```bash
    archive/.venv/bin/python -m streamlit run research/retrieval-eval/explorer_app.py --server.port 8503
    ```
- **[vision/](vision/app.py):**
  - `app.py`: Streamlit VLM clothing analysis UI powered by NVIDIA NIM (reads `NVIDIA_API_KEY` from `research/vision/.env`).
  - Launch from repo root:
    ```bash
    archive/.venv/bin/python -m streamlit run research/vision/app.py --server.port 8502
    ```
- **[llm_benchmark/](llm_benchmark/server.py):**
  - `server.py`: Local HTTP server & web UI (zero external web dependencies) for benchmarking LLM providers/models (reads API keys from `research/llm_benchmark/.env`).
  - Launch from repo root (defaults to `http://127.0.0.1:8787`):
    ```bash
    python3 research/llm_benchmark/server.py
    ```
