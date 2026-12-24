# PickWise AI — Research (R&D & Evaluation)

This directory is dedicated to retrieval quality evaluation, model comparisons, and Vision-Language Model (VLM) experiments.

## Folder Structure

- **[retrieval-eval/](retrieval-eval/explorer_app.py):**
  - `explorer_app.py`: Streamlit UI comparing `Embedding`, `BM25`, `Weighted RRF`, and `Cross-Encoder` (`Trendyol/TY-ecomm-asure-relevance`, `BAAI/bge-reranker-v2-m3`) over `archive/shared/data/koton_models.csv`, plus `golden_queries.json` (`Recall@10`, `MRR@5`) evaluation.
  - Launch from repo root:
    ```bash
    archive/.venv/bin/python -m streamlit run research/retrieval-eval/explorer_app.py
    ```
  - CPU-only fallback (when `Retrieval.API` already occupies GPU VRAM):
    ```bash
    CUDA_VISIBLE_DEVICES="" archive/.venv/bin/python -m streamlit run research/retrieval-eval/explorer_app.py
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
