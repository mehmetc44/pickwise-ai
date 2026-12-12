# Three-Stage Hybrid Product Search

PickWise AI replaces pure keyword matching with a three-stage neural and lexical retrieval pipeline implemented across [`SearchProductsQueryHandler`](../src/Services/Catalog/Catalog.Application/Products/Queries/SearchProducts/SearchProductsQuery.cs), [`ProductRepository`](../src/Services/Catalog/Catalog.Infrastructure/Repositories/ProductRepository.cs), and `Retrieval.API`.

---

## End-to-End Retrieval Pipeline

```mermaid
flowchart TD
    Req["POST /products/search (Query, Filters, SearchMode, Pagination)"] --> Embed["Retrieval.API: POST /embed (768-dim Bi-Encoder)"]
    Embed --> Stage1["Stage 1: Hard SQL Filters + pgvector Cosine Search"]
    Stage1 -->|"AllowedModelIds + VectorRanked"| Stage2["Stage 2: Turkish FTS (websearch_to_tsquery) Scoped to AllowedModelIds"]
    Stage1 -->|"Rank_vec"| RRF["Weighted RRF Fusion (k = 20)"]
    Stage2 -->|"Rank_kw"| RRF
    RRF -->|"Top-N RRF Candidates"| CheckRerank{"useReranker && offset == 0?"}
    CheckRerank -->|"Yes"| BuildText["BuildRerankerText + Retrieval.API: POST /rerank (Cross-Encoder)"]
    BuildText --> Hydrate["Project ProductDto (Preferred Color/Variant + Scores)"]
    CheckRerank -->|"No (Tail or offset > 0)"| Hydrate
```

---

## Stage 1: Query Embedding, Hard SQL Filters & `pgvector` Cosine Search

1. **Query Embedding (`Retrieval.API` `POST /embed`):**
   - `Catalog.API` sends the raw query text to `Retrieval.API` via `IRetrievalClient`.
   - [`EmbedderService`](../src/Services/AI/Retrieval.API/app/services/embedder_service.py) encodes the query using `Trendyol/TY-ecomm-embed-multilingual-base-v1.2.0` into an L2-normalized **768-dimensional** `float32` vector.
   - Runs in `float16` on CUDA by default, automatically falls back to CPU on `torch.cuda.OutOfMemoryError`, and validates against `NaN` outputs.
2. **Candidate Pool Sizing:**
   - `SearchProductsQueryHandler` computes:
     `stage1Pool = max(rerankTopN * 2, (offset + limit) * 2, 100)`
     (where `limit` is clamped to `1..100` and `rerankTopN` defaults to `25`, clamped to `1..100`).
3. **Hard SQL Filtering + Vector Ranking (`SearchVectorCandidatesAsync`):**
   - Filters are applied directly in SQL over `product_models` (`pm`) and `product_variants` (`pv`) so vector candidates always satisfy strict user constraints:
     - **`gender`:** Case-insensitive match (`pm.gender ILIKE @gender`).
     - **`categoryId` / `category`:** Hierarchical subtree match via `pm.category_id = @catId OR EXISTS (SELECT 1 FROM categories c WHERE c.id = @catId AND pm.category_path ILIKE c.full_path || '%')`, or substring `ILIKE` on `pm.category_path`.
     - **Multi-color (`color` + `colors`):** Deduplicated `OR` predicates (`pv.color ILIKE @color0 OR pv.color ILIKE @color1 ...`) inside an `EXISTS` subquery over `product_variants`.
     - **Size (`size`):** Case-insensitive JSONB array membership via `jsonb_array_elements_text(pv.sizes)`.
     - **Price Range (`minPrice`, `maxPrice`):** Variant price bounds (`pv.price >= @minPrice`, `pv.price <= @maxPrice`).
   - Orders matching models by cosine distance (`pm.embedding <=> @vec::vector`) and computes `similarity = 1 - distance`.
   - Returns **both** the complete set of `AllowedModelIds` (for scoping Stage 2) and the top `stage1Pool` `VectorRanked` pairs.

---

## Stage 2: Turkish Full-Text Search & Weighted RRF

1. **Scoped Lexical Retrieval (`SearchKeywordCandidatesAsync`):**
   - Runs PostgreSQL Full-Text Search strictly against `pm.model_group_id = ANY(@allowed)` so keyword results never bypass Stage 1 hard filters.
   - Builds a Turkish `tsvector` over `name`, `category_path`, `fabric`, and `description`, parses the query with `websearch_to_tsquery('turkish', @query)`, and ranks matches with `ts_rank_cd(...)`.
2. **Weighted Reciprocal Rank Fusion (RRF):**
   - Combines the vector ranking and keyword ranking using `RrfK = 20`:
     $$\text{RRF}(m) = \frac{w_{\text{vec}}}{20 + \text{rank}_{\text{vec}}(m)} + \frac{w_{\text{kw}}}{20 + \text{rank}_{\text{kw}}(m)}$$
   - Three preset search modes adjust the balance between semantic intent and exact keyword precision:

| `SearchMode` | Vector Weight ($w_{\text{vec}}$) | Keyword Weight ($w_{\text{kw}}$) | Intended Use |
| :--- | :---: | :---: | :--- |
| `balanced` *(default)* | `0.50` | `0.50` | General storefront and assistant search |
| `exact` | `0.35` | `0.65` | Queries where exact product/fabric/model terms matter most |
| `semantic` | `0.80` | `0.20` | Descriptive, style-oriented, or fuzzy intent queries |

---

## Stage 3: Cross-Encoder Reranking & Pagination Strategy

1. **Reranker Document Formatting (`ProductTextBuilder.BuildRerankerText`):**
   Each candidate model in the Top-N RRF pool is serialized into a structured Turkish text representation:
   ```text
   {Colors} | {Name} | Kategori: {CategoryPath} | Kumaş: {Fabric} | Özellikler: {Key: Value, ...} | Açıklama: {Description}
   ```
2. **Cross-Encoder Scoring (`Retrieval.API` `POST /rerank`):**
   - [`RerankerService`](../src/Services/AI/Retrieval.API/app/services/reranker_service.py) loads `Trendyol/TY-ecomm-asure-relevance` in `float32` (required by the Trendyol ESCI Cross-Encoder head; falls back to CPU on CUDA OOM).
   - Candidate texts are sorted by string length before batching (`max_length = 384`, `batch_size = 32`) to minimize tokenizer padding overhead.
   - **4-class ESCI scoring:** When the model outputs 4 logits, probabilities are computed with `softmax` and combined as:
     $$\text{score} = P(\text{class } 3) + 0.35 \cdot P(\text{class } 2)$$
   - **Binary/single-logit fallback:** For single-logit rerankers (such as `BAAI/bge-reranker-v2-m3`), scores fall back to `sigmoid(logits)`.
3. **First-Page Reranking & Fast Tail Pagination:**
   - Cross-Encoder reranking executes **only when `useReranker == true && offset == 0`**, scoring the top `rerankTopN` candidates (default `25`).
   - If `limit > rerankTopN`, remaining slots are filled from the RRF tail.
   - Subsequent pages (`offset > 0`, e.g., storefront *"Load More"*) skip the Cross-Encoder and slice directly from the RRF ranking to keep pagination latency low and result ordering stable.
4. **Variant Color Projection:**
   - When projecting each `ProductModel` to `ProductDto`, `CatalogMappingConfig` receives `preferredColor` and `preferredColors` so the displayed representative variant and thumbnail match the user's color filter when possible.

---

## Offline Retrieval Evaluation (`research/retrieval-eval`)

The [`research/retrieval-eval/`](../research/README.md) workspace contains a Streamlit evaluation harness (`explorer_app.py`) and `golden_queries.json` used to benchmark Embedding-only, BM25, Weighted RRF, and Cross-Encoder configurations (`Trendyol/TY-ecomm-asure-relevance` vs. `BAAI/bge-reranker-v2-m3`) with `Recall@10` and `MRR@5` metrics.
