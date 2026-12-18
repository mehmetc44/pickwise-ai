# AI Models (`models/`)

This directory stores the physical HuggingFace model weights used **offline** by `Retrieval.API` and future AI services. Large weight files (`~3.5 GB`) are excluded via `.gitignore`; only this `README.md` is tracked in Git.

## Directory Layout and Active Models

| Directory | Active Model (HuggingFace Repo ID) | Purpose | Used By |
| :--- | :--- | :--- | :--- |
| `embeddings/` | `Trendyol/TY-ecomm-embed-multilingual-base-v1.2.0` *(+ `Alibaba-NLP/new-impl`)* | Encodes Turkish / multilingual text into `768`-dimensional semantic vectors | [Retrieval.API](../src/Services/AI/Retrieval.API/app/services/embedder_service.py) (`POST /embed`) |
| `rerankers/` | `Trendyol/TY-ecomm-asure-relevance` *(optional fallback: `BAAI/bge-reranker-v2-m3`)* | Scores and reranks `(query, candidate)` pairs with a Cross-Encoder | [Retrieval.API](../src/Services/AI/Retrieval.API/app/services/reranker_service.py) (`POST /rerank`) |
| `vision/` *(planned)* | *Not added yet* | Visual search / clothing embedding models | `Retrieval.API` |

## Docker / Container Usage

Large model weights are not baked into container images (no `COPY`). Instead, mount this directory as a read-only volume:

```yaml
volumes:
  - ./models:/models:ro
```
