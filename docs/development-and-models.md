# Local Development, Offline Models & Operations

This guide covers environment configuration, offline HuggingFace model management, hardware execution modes, and developer observability tools across the **PickWise AI** workspace.

---

## Offline AI Model Management (`models/`)

`Retrieval.API` loads HuggingFace Bi-Encoder and Cross-Encoder weights **offline** from [`models/`](../models/README.md) (`local_files_only=True` for the Cross-Encoder and local `cache_folder` for the Bi-Encoder). Large weight files (`~3.5 GB`) are excluded via `.gitignore`.

| Directory | Active Model (`HuggingFace Repo ID`) | Task | Consuming Service |
| :--- | :--- | :--- | :--- |
| `models/embeddings/` | `Trendyol/TY-ecomm-embed-multilingual-base-v1.2.0` *(+ `Alibaba-NLP/new-impl`)* | Encodes text into `768`-dim semantic vectors | [`Retrieval.API`](../src/Services/AI/Retrieval.API/app/services/embedder_service.py) (`POST /embed`) |
| `models/rerankers/` | `Trendyol/TY-ecomm-asure-relevance` *(optional alternative: `BAAI/bge-reranker-v2-m3`)* | Cross-Encoder relevance scoring & reranking | [`Retrieval.API`](../src/Services/AI/Retrieval.API/app/services/reranker_service.py) (`POST /rerank`) |
| `models/vision/` | *(planned)* | Future visual embedding / image search models | `Retrieval.API` |

### Container Volume Pattern
When containerizing `Retrieval.API`, model weights are not baked into images; instead, mount `models/` read-only:

```yaml
volumes:
  - ./models:/models:ro
```

---

## Hardware Profiles & Fallbacks

- **GPU (CUDA) Default (`Retrieval.API`):**
  - `RETRIEVAL_DEVICE=cuda`, `RETRIEVAL_EMBED_DTYPE=float16`, `RETRIEVAL_MAX_BATCH=64`, `RETRIEVAL_RERANK_MAX_LENGTH=384`, `RETRIEVAL_RERANK_BATCH_SIZE=32`.
  - `EmbedderService` runs in `float16` on CUDA; `RerankerService` intentionally loads in `float32` because the Trendyol ESCI Cross-Encoder classification head expects FP32 precision.
  - Both services catch `torch.cuda.OutOfMemoryError`, clear CUDA cache, and fall back to `cpu` automatically.
- **CPU-Only Machines:**
  - Set `RETRIEVAL_DEVICE=cpu` in `src/Services/AI/Retrieval.API/.env`. Note that if the Bi-Encoder produces `NaN` values on a given backend/dtype, switch `RETRIEVAL_EMBED_DTYPE=float32`.
- **Offline / Local LLM Execution:**
  - If external keys (`OPENROUTER_API_KEY`, `DEEPSEEK_API_KEY`, `NVIDIA_API_KEY`) are omitted or providers rate-limit, `LLMGateway` automatically falls back to local **Ollama** (`http://localhost:11434/v1`) configured with `qwen3.5:4b` (`fast` / `reasoning`) and `qwen2.5vl:3b` (`vision`).

---

## Environment Configuration Hierarchy

### 1. Aspire Orchestrator (`src/Aspire/eShop.AppHost/.env`)
`eShop.AppHost.csproj` copies `.env` to the build output directory (`PreserveNewest`) so `aspire run` works regardless of the working directory. It provides:
- `ConnectionStrings__catalog-db` (passed to `catalog-api`)
- `OPENROUTER_API_KEY`, `DEEPSEEK_API_KEY`, `NVIDIA_API_KEY` (passed to `llm-gateway`)
- `LANGCHAIN_TRACING_V2`, `LANGCHAIN_API_KEY`, `LANGCHAIN_ENDPOINT`, `LANGCHAIN_PROJECT` (passed to `assistant-api` and `langgraph-studio`)

### 2. Service-Level `.env` Files (Standalone Runs & Service Tuning)
Each service also includes a `.env.example` template for running standalone or tuning service-specific options:

| Service | Template Path | Key Settings |
| :--- | :--- | :--- |
| `Catalog.API` | `src/Services/Catalog/Catalog.API/.env.example` | `ConnectionStrings__catalog-db` |
| `Retrieval.API` | `src/Services/AI/Retrieval.API/.env.example` | `RETRIEVAL_PORT`, model IDs & directories, `RETRIEVAL_DEVICE`, dtype, batch sizes |
| `Assistant.API` | `src/Services/AI/Assistant.API/.env.example` | `ASSISTANT_PORT`, `ASSISTANT_CATALOG_API_URL`, `ASSISTANT_LLM_GATEWAY_URL`, `ASSISTANT_DEFAULT_MODEL`, search limits, vision resize/quality settings, LangSmith keys |

---

## Developer & Debugging Endpoints

| Tool / UI | URL (Default Local Port) | Purpose |
| :--- | :--- | :--- |
| **Aspire Dashboard** | Printed at `aspire run` startup | Unified logs, metrics, distributed OTLP traces, and resource health |
| **WebApp** | `http://localhost:4200` | Angular 21 storefront & integrated AI chat drawer |
| **ApiGateway Swagger** | `http://localhost:8080/swagger` | Gateway Swagger UI |
| **Catalog.API Swagger** | `http://localhost:5205/swagger` | Test product, category, color, and hybrid search endpoints |
| **LLMGateway Swagger** | `http://localhost:5290/swagger` | Inspect `/v1/models` and test `/v1/chat/completions` |
| **Retrieval.API Docs** | `http://localhost:8000/docs` | FastAPI Swagger UI for `/embed`, `/rerank`, `/health`, `/info` |
| **Assistant.API Docs** | `http://localhost:8010/docs` | FastAPI Swagger UI for `/chat` and `/health` |
| **LangGraph Studio** | `http://localhost:2024` | Visual LangGraph node/state debugger (`langgraph dev`) |
| **Research Evaluators** | `archive/.venv/bin/streamlit run research/retrieval-eval/explorer_app.py` | Interactive retrieval quality benchmarking against `golden_queries.json` |
