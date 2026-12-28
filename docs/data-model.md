# Catalog Data Model & Clean Architecture

The Catalog domain (`src/Services/Catalog`) is implemented as a **Clean Architecture** .NET 10 service backed by **PostgreSQL** with the **`pgvector`** extension, **Entity Framework Core**, **MediatR** (CQRS), and **Mapster**.

---

## Relational & Vector Schema

```mermaid
erDiagram
    categories ||--o{ product_models : "category_id"
    product_models ||--o{ product_variants : "model_group_id"

    categories {
        int id PK
        int parent_id
        string name
        string slug
        smallint level
        string full_path
        bool is_leaf
    }

    product_models {
        string model_group_id PK
        string representative_product_id
        int category_id FK
        string name
        string brand
        string gender
        string category_path
        string description
        string fabric
        jsonb attributes
        string content_hash
        vector_768 embedding
        tsvector search_tsv
        datetime created_at
        datetime updated_at
    }

    product_variants {
        string product_id PK
        string model_group_id FK
        string sku
        string color
        decimal price
        string currency
        string availability
        jsonb sizes
        jsonb images
        string product_url
        datetime updated_at
    }
```

### Table Breakdown (from [`CatalogDbContext`](../src/Services/Catalog/Catalog.Infrastructure/Data/CatalogDbContext.cs))

- **`categories`**
  - Stores a hierarchical category tree (`id` identity column, `parent_id`, `name`, `slug`, `level`, `full_path`, `is_leaf`).
  - `full_path` enables fast ancestor/descendant filtering across nested categories (`pm.category_path ILIKE c.full_path || '%'`).
- **`product_models`**
  - Represents a logical product model (`model_group_id` primary key) shared across color/size variants.
  - Stores normalized metadata (`name`, `brand`, `gender`, `category_path`, `description`, `fabric`), flexible `jsonb` `attributes`, a `content_hash` for idempotent embedding/ingestion tracking, a `vector(768)` `embedding` column mapped via `Pgvector.Vector`, and a `tsvector` column (`search_tsv`) maintained automatically by the `trg_product_models_search_tsv` `BEFORE INSERT OR UPDATE` trigger for weighted Turkish Full-Text Search.
- **`product_variants`**
  - Represents sellable SKU/color entries (`product_id` primary key) linked to `product_models` via `model_group_id`.
  - Stores `color`, `price`, `currency`, `availability`, `product_url`, and `jsonb` arrays for `sizes` and `images`.

---

## Clean Architecture Layers (`src/Services/Catalog/`)

| Layer | Project | Responsibilities |
| :--- | :--- | :--- |
| **Domain** | `Catalog.Domain` | Core entities (`Category`, `ProductModel`, `ProductVariant`), domain primitives (`Entity<TId>`, `ValueObject`, `IDomainEvent`, `Money`), and repository interfaces (`IProductRepository`, `ICategoryRepository`) |
| **Application** | `Catalog.Application` | MediatR queries (`GetProductsQuery`, `GetProductByIdQuery`, `SearchProductsQuery`, `GetColorsQuery`, category queries), DTOs, Mapster `CatalogMappingConfig`, `IRetrievalClient`, and `ProductTextBuilder` |
| **Infrastructure** | `Catalog.Infrastructure` | `CatalogDbContext` (Npgsql + `UseVector()`), EF Core migrations, `ProductRepository` / `CategoryRepository` (including raw parameterized SQL for `pgvector`, Turkish FTS, and `jsonb` size filtering), and `RetrievalHttpClient` |
| **Presentation** | `Catalog.API` | ASP.NET Core Minimal API endpoints (`ProductEndpoints`, `CategoryEndpoints`), CORS, OpenAPI/Swagger, and Aspire `ServiceDefaults` integration |

---

## Catalog HTTP Endpoints

- **Products (`/products`)** — [`ProductEndpoints.cs`](../src/Services/Catalog/Catalog.API/Endpoints/ProductEndpoints.cs)
  - `POST /products/search` — Three-stage hybrid search (`SearchProductsRequest` with `query`, `limit`, `offset`, `gender`, `category`, `categoryId`, `color`, `colors`, `size`, `minPrice`, `maxPrice`, `searchMode`, `useReranker`, `rerankTopN`).
  - `GET /products` — Paginated catalog listing (`page`, `pageSize`, filters, `q`, `sortBy`: `price-asc`, `price-desc`, `newest`).
  - `GET /products/colors` — Distinct non-empty variant colors used by `Assistant.API` for grounded SQL filtering.
  - `GET /products/{id}` — Lookup by `product_id`, `representative_product_id`, or `model_group_id` with full variant details.
- **Categories (`/categories`)** — [`CategoryEndpoints.cs`](../src/Services/Catalog/Catalog.API/Endpoints/CategoryEndpoints.cs)
  - `GET /categories` — Root categories with optional hierarchical subcategories (`includeSub`).
  - `GET /categories/popular` — Popular categories (`limit`) for storefront showcases.
  - `GET /categories/{id}` & `GET /categories/{id}/subcategories` — Single category details and direct children.

---

## Search & Filter Indexes

Created idempotently by [`SearchIndexInitializer`](../src/Services/Catalog/Catalog.Infrastructure/Data/SearchIndexInitializer.cs) on `Catalog.API` startup and by `catalog-ingestor/app/db_sync.py`:

| Index Name | Table / Column | Type | Purpose |
| :--- | :--- | :--- | :--- |
| `idx_product_models_search_tsv` | `product_models (search_tsv)` | `GIN` | Inverted Turkish full-text index (`A`: name, `B`: category + fabric, `C`: JSONB attribute values, `D`: description) |
| `idx_product_models_embedding` | `product_models (embedding)` | `HNSW (vector_cosine_ops)` | Approximate nearest-neighbor cosine similarity search for `pgvector` |
| `idx_product_models_gender` | `product_models (gender)` | `B-Tree` | Fast hard filtering by `gender` |
| `idx_product_variants_price` | `product_variants (price)` | `B-Tree` | Fast hard filtering by `minPrice` / `maxPrice` |
