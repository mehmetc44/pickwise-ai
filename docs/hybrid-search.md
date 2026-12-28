# Three-Stage Hybrid Product Search

PickWise AI replaces pure keyword matching with a three-stage neural and lexical retrieval pipeline implemented across [`SearchProductsQueryHandler`](../src/Services/Catalog/Catalog.Application/Products/Queries/SearchProducts/SearchProductsQuery.cs), [`ProductRepository`](../src/Services/Catalog/Catalog.Infrastructure/Repositories/ProductRepository.cs), and `Retrieval.API`.

---

## End-to-End Retrieval Pipeline

```mermaid
flowchart TD
    Req["POST /products/search (Query, Filters, SearchMode, Pagination)"] --> Embed["Retrieval.API: POST /embed (768-dim Bi-Encoder)"]
    Embed --> Stage1["Stage 1: Hard SQL Filters + pgvector Cosine Search (HNSW, LIMIT topK)"]
    Req --> Stage2["Stage 2: Hard SQL Filters + Indexed Turkish FTS (search_tsv + GIN, LIMIT topK)"]
    Stage1 -->|"Similarity"| RSF["Min-Max RSF Fusion (α)"]
    Stage2 -->|"RankScore"| RSF
    RSF -->|"Top-N RSF Candidates (default 32)"| CheckRerank{"useReranker && offset == 0?"}
    CheckRerank -->|"Yes"| BuildText["BuildRerankerText + Retrieval.API: POST /rerank (Cross-Encoder)"]
    BuildText --> Hydrate["Project ProductDto (Preferred Color/Variant + Scores)"]
    CheckRerank -->|"No (Tail or offset > 0)"| Hydrate
```

Both Stage 1 and Stage 2 push the exact same hard SQL filters directly into PostgreSQL and apply `LIMIT @topK`, so the application never streams thousands of candidate model IDs over the wire just to pass `ANY(@allowed)`.

---

## Stage 1: Query Embedding, Hard SQL Filters & `pgvector` Cosine Search

1. **Query Embedding (`Retrieval.API` `POST /embed`):**
   - `Catalog.API` sends the raw query text to `Retrieval.API` via `IRetrievalClient`.
   - [`EmbedderService`](../src/Services/AI/Retrieval.API/app/services/embedder_service.py) encodes the query using `Trendyol/TY-ecomm-embed-multilingual-base-v1.2.0` into an L2-normalized **768-dimensional** `float32` vector.
   - Runs in `float16` on CUDA by default, automatically falls back to CPU on `torch.cuda.OutOfMemoryError`, and validates against `NaN` outputs.
2. **Candidate Pool Sizing:**
   - `SearchProductsQueryHandler` computes:
     `stage1Pool = max(rerankTopN * 2, (offset + limit) * 2, 100)`
     (where `limit` is clamped to `1..100` and `rerankTopN` defaults to `32`, clamped to `1..100`).
3. **Hard SQL Filtering + Vector Ranking (`SearchVectorCandidatesAsync`):**
   - Filters are applied directly in SQL over `product_models` (`pm`) and `product_variants` (`pv`) so vector candidates always satisfy strict user constraints:
     - **`gender`:** Case-insensitive match (`pm.gender ILIKE @gender`).
     - **`categoryId` / `category`:** Hierarchical subtree match via `pm.category_id = @catId OR EXISTS (SELECT 1 FROM categories c WHERE c.id = @catId AND pm.category_path ILIKE c.full_path || '%')`, or substring `ILIKE` on `pm.category_path`.
     - **Multi-color (`color` + `colors`):** Deduplicated `OR` predicates (`pv.color ILIKE @color0 OR pv.color ILIKE @color1 ...`) inside an `EXISTS` subquery over `product_variants`.
     - **Size (`size`):** Case-insensitive JSONB array membership via `jsonb_array_elements_text(pv.sizes)`.
     - **Price Range (`minPrice`, `maxPrice`):** Variant price bounds (`pv.price >= @minPrice`, `pv.price <= @maxPrice`).
   - Orders matching models by cosine distance (`pm.embedding <=> @vec::vector`) backed by the `HNSW` index (`idx_product_models_embedding`) and returns **only the top `stage1Pool` rows** via `LIMIT @topK`.

---

## Stage 2: Indexed Turkish FTS (`search_tsv` + `GIN`) & Min-Max RSF

### Why `search_tsv` (`tsvector`) + `GIN` Index?

Previously, every search computed `to_tsvector('turkish', ...)` on the fly across all ~12,000 rows (`~2,070 ms`). Adding a stored `tsvector` column (maintained automatically by a PostgreSQL `BEFORE INSERT OR UPDATE` trigger) and a `GIN` (*Generalized Inverted Index*) gives PostgreSQL the same inverted-index model as Elasticsearch/BM25:

1. **`search_tsv` (`tsvector` column — "pre-stemmed word map"):**
   Tokenizes and stems Turkish text **once** on every `INSERT` or `UPDATE`, removing stopwords and tagging each lexeme with a field weight:
   - **A:** `name`
   - **B:** `category_path` + `fabric`
   - **C:** `attributes` string values (`jsonb_to_tsvector('turkish', COALESCE(attributes, '{}'::jsonb), '["string"]')`, so JSON keys do not pollute matches)
   - **D:** `description`

   Example for 3 products:

   | Row | Original text | Stored `search_tsv` (`tsvector`) |
   | :--- | :--- | :--- |
   | **Row 1** | *"Saç Örgüsü Balıkçı Yaka Kazak"* (`%30 Yün`) | `'saç':A 'örgü':A 'balıkç':A 'yaka':A 'kazak':A 'yün':B` |
   | **Row 2** | *"Örgü Dokulu Bisiklet Yaka Kazak"* (`%100 Pamuk`) | `'örgü':A 'doku':A 'bisiklet':A 'yaka':A 'kazak':A 'pamuk':B` |
   | **Row 3** | *"Slim Fit Pamuklu Gömlek"* (`%100 Pamuk`) | `'slim':A 'fit':A 'pamuk':A,B 'gömlek':A` |

2. **`GIN` index (`idx_product_models_search_tsv` — "inverted dictionary"):**
   `search_tsv` maps *row → words*. Searching needs *word → rows*. The `GIN` index stores that inverted lookup table:

   | Lexeme | Matching Rows |
   | :--- | :--- |
   | `'gömlek'` | `[Row 3]` |
   | `'kazak'` | `[Row 1, Row 2]` |
   | `'örgü'` | `[Row 1, Row 2]` |
   | `'pamuk'` | `[Row 2, Row 3]` |
   | `'yün'` | `[Row 1]` |

   When a user searches `"yün örgü kazak"`, PostgreSQL jumps straight to Rows 1 and 2 via the index and never scans the other ~11,998 rows — cutting FTS latency from **`~2,070 ms` down to `< 15 ms`**. Because `search_tsv` is maintained by the `trg_product_models_search_tsv` `BEFORE INSERT OR UPDATE` trigger, PostgreSQL keeps both the column and the `GIN` index automatically in sync with `catalog-ingestor` upserts.

### Weighted `OR` Matching + Exact-`AND` Boost

The previous `websearch_to_tsquery('turkish', @query)` required **every** query word to appear in a product (`AND`). Natural-language requests with extra adjectives (`"tok"`, `"sarkmayan"`, `"kayağa gitmelik"`) returned **0 FTS results on 43.8% of golden queries**.

`SearchKeywordCandidatesAsync` now parses queries with `plainto_tsquery('turkish', @query)` to build both `tsq_and` and `tsq_or` (replacing `' & '` with `' | '`):
- **Candidate match:** `pm.search_tsv @@ q.tsq_or` (eliminating zero-result drops on descriptive queries).
- **Relevance score:** `ts_rank(pm.search_tsv, q.tsq_or, 32) + CASE WHEN pm.search_tsv @@ q.tsq_and THEN 1.0 ELSE 0.0 END`, so exact all-term matches always rank strictly above partial matches while normalized weighted overlap orders the rest.
- **Safe empty/stopword queries:** `NULLIF(..., '')` guarantees stopword-only or punctuation-only queries evaluate `q.tsq_or IS NULL` and return 0 rows without SQL syntax errors.

### Min-Max Relative Score Fusion (RSF)

Vector cosine similarities (`Similarity`) and Turkish FTS scores (`RankScore`) are each normalized to `[0, 1]` before blending:
$$\hat{s}_i = \begin{cases} \operatorname{clamp}(s_i, 0, 1), & \max(s) - \min(s) \le 10^{-12} \\ \dfrac{s_i - \min(s)}{\max(s) - \min(s)}, & \text{otherwise} \end{cases}$$

The single/equal-score clamp guard ensures a lone weak `OR` keyword match does not inflate to `1.0`, while an exact `AND` match (`score >= 1.0`) retains `1.0`. The normalized scores are combined linearly (missing candidates contribute `0.0`), with deterministic tie-breaking by `model_group_id`:
$$\text{RSF}(m) = \alpha \cdot \text{vec}_{\text{norm}}(m) + (1 - \alpha) \cdot \text{kw}_{\text{norm}}(m)$$

| `SearchMode` | Vector Weight ($\alpha$) | Keyword Weight ($1 - \alpha$) | Intended Use |
| :--- | :---: | :---: | :--- |
| `balanced` *(default)* | `0.55` | `0.45` | General storefront and assistant search (5-Fold CV winner) |
| `exact` | `0.35` | `0.65` | Queries where exact product/fabric/model terms matter most |
| `semantic` | `0.75` | `0.25` | Descriptive, style-oriented, or fuzzy intent queries |

**Why Min-Max RSF over Weighted RRF?**
Unlike rank-only RRF, Min-Max RSF preserves the magnitude of PostgreSQL FTS's `AND +1.0` exact-match bonus and the cosine similarity gap. On the 51-query 12K-catalog golden benchmark (5-Fold CV without Cross-Encoder), Min-Max RSF (`α = 0.55`) outperformed Weighted RRF (`0.50/0.50, k = 15`) on Top-5 quality (**`Precision@5: 0.7451 vs 0.6824`**, **`NDCG@5: 0.7624 vs 0.7053`**, **`Hit@5: 0.9804 vs 0.9412`**) and prevented partial-keyword false positives (e.g., matching only `"kemerli"` on `"kemerli elbise"`) in live side-by-side testing.

> **API Compatibility:** `ProductDto.RrfScore` (serialized as `rrfScore` in JSON) carries the computed Min-Max RSF score so existing WebApp and Assistant clients require no breaking contract change.

---

## Stage 3: Cross-Encoder Reranking & Pagination Strategy

1. **Reranker Document Formatting (`ProductTextBuilder.BuildRerankerText`):**
   Each candidate model in the Top-N RSF pool is serialized into a structured Turkish text representation:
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
   - Cross-Encoder reranking executes **only when `useReranker == true && offset == 0`**, scoring the top `rerankTopN` candidates (default **`32`**, matching `rerank_batch_size = 32` for a single GPU forward pass).
   - If `limit > rerankTopN`, remaining slots are filled from the RSF tail.
   - Subsequent pages (`offset > 0`, e.g., storefront *"Load More"*) skip the Cross-Encoder and slice directly from the RSF ranking to keep pagination latency low and result ordering stable.
4. **Variant Color Projection:**
   - When projecting each `ProductModel` to `ProductDto`, `CatalogMappingConfig` receives `preferredColor` and `preferredColors` so the displayed representative variant and thumbnail match the user's color filter when possible.

---

## Live Retrieval Evaluation (`research/retrieval-eval`)

The [`research/retrieval-eval/`](../research/README.md) workspace connects directly to live PostgreSQL (`catalogdb`) and `Retrieval.API` (`/embed`, `/rerank`) via [`core/db_search.py`](../research/retrieval-eval/core/db_search.py), [`core/fusion.py`](../research/retrieval-eval/core/fusion.py), [`core/rerank_eval.py`](../research/retrieval-eval/core/rerank_eval.py), [`core/blind_ab.py`](../research/retrieval-eval/core/blind_ab.py), and [`explorer_app.py`](../research/retrieval-eval/explorer_app.py):

- Compares single-engine baselines (`pgvector`, legacy strict-`AND` FTS, indexed `OR + AND-boost + setweight` FTS, `BM25Okapi`) and 4 Stage-1 fusion methods (**Weighted RRF**, **Min-Max RSF**, **DBSF 3σ**, **CombMNZ**) using **Stratified 5-Fold Cross-Validation** on the 51-query 12K-catalog golden dataset (`golden_queries.json`).
- Tracks **`Recall@100/50/20/5`**, **`Precision@5`**, **`Hit@1/5`**, **`MRR@5`**, **`NDCG@5`**, **`MAP@20`**, per-bucket breakdowns (`exact / semantic / filtered / tricky`), and per-stage latency (`ms`).
- Includes a **Stage-2 Cross-Encoder Reranker** tab with pointwise disk score caching (`.cache_rerank_scores.json`), `Top-N` Pareto sweeps, and automatic JSON export (`results/stage1_results.json`, `results/stage2_rerank_results.json`).
- Includes a **Side-by-Side A/B Comparison** tab (open mode with Stage-1 ranks and Reranker scores, plus optional blind randomized mode with persistent vote logging in `results/blind_ab_votes.json`).
