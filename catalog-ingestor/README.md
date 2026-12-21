# Catalog Ingestor

Standalone 3-stage **CSV-first** ingestion pipeline and Streamlit control panel for scraping Koton apparel products, recovering canonical colors from URL slugs, generating embeddings via `Retrieval.API` (`POST /embed`) into CSV, and syncing models/variants/embeddings into PostgreSQL (`pgvector`) — **with zero local PyTorch dependencies**.

## Workflow

1. **Scrape -> CSV (`data/koton_products.csv`, `data/koton_models.csv`)** — WAF-aware, resumable Koton scraping with URL-slug sub-color recovery.
2. **Embed CSV -> CSV (`data/koton_embeddings.csv`)** — Calls `Retrieval.API` (`POST /embed`) in batches, caches `(model_group_id, content_hash, embedding)`, and skips unchanged models on subsequent runs.
3. **Sync -> PostgreSQL (`pgvector`)** — Idempotently upserts `categories` (3-level taxonomy), `product_models` (with precomputed embeddings when hashes match), and `product_variants`, then ensures the HNSW cosine index exists.

## Setup

```bash
cd catalog-ingestor
uv sync
cp .env.example .env  # Optional; defaults match local Aspire/Postgres ports
```

## Visual Control Panel (Streamlit UI)

```bash
cd catalog-ingestor
uv run streamlit run ui.py --server.port 8503
```

The UI provides:
- Live KPIs for CSV models, variants, embeddings, DB counts, and `Retrieval.API` status.
- Button-driven background jobs with live progress and cooperative stop for **Scrape -> CSV**, **Embed CSV**, and **Sync -> DB**.
- Filterable/paginated tables with product thumbnails for both **CSV Products** (models + variants) and **DB Products** (PostgreSQL).

## CLI Usage

```bash
cd catalog-ingestor

# Check live database counts and embedding coverage
uv run python -m app.cli stats

# Full CSV-first pipeline: scrape -> embed-csv -> sync
uv run python -m app.cli all --target 10000 --workers 4 --delay 0.35 --seed-from-db

# Individual stages
uv run python -m app.cli scrape --target 10000 --workers 4 --delay 0.35 --seed-from-db
uv run python -m app.cli embed-csv --batch-size 32
uv run python -m app.cli sync

# Direct DB embedding fallback (only for models already in DB with NULL embeddings)
uv run python -m app.cli embed --batch-size 32
```

> Make sure `Retrieval.API` is running before `embed-csv` / `embed`, and PostgreSQL is running before `sync`, `stats`, and `--seed-from-db`.
