# Retrieval.API

TEI-compatible AI service serving the Bi-Encoder (`Trendyol/TY-ecomm-embed-multilingual-base-v1.2.0`) and Cross-Encoder (`Trendyol/TY-ecomm-asure-relevance`) models on GPU or CPU.

## Folder Structure

```text
app/
├── main.py                        # Application entry point (lifespan + router)
├── endpoints.py                   # HTTP routes (/, /embed, /rerank, /health, /info)
├── schemas/                       # Request / response DTO models (one class per file)
│   ├── embed_request.py
│   ├── rerank_request.py
│   ├── rerank_item.py
│   ├── health_response.py
│   └── info_response.py
├── config.py                      # .env settings
└── services/
    ├── embedder_service.py        # Bi-Encoder loading and vector generation
    └── reranker_service.py        # Cross-Encoder loading and reranking
```

## Endpoints

- **`GET /`** -> Redirects directly to **Swagger UI** (`/docs`).

### `POST /embed`

```json
{
  "inputs": ["askısız bordo elbise"],
  "normalize": true,
  "truncate": true
}
```

Response: `[[0.0123, -0.0456, ...]]` (list of 768-dimensional unit vectors)

### `POST /rerank`

```json
{
  "query": "askısız bordo elbise",
  "texts": ["Bordo | Askılı Elbise", "Bordo | Kolsuz Straplez Elbise"],
  "truncate": true
}
```

Response (sorted by score descending):

```json
[
  { "index": 1, "score": 0.9378 },
  { "index": 0, "score": 0.1421 }
]
```

### `GET /health` and `GET /info`

Returns model loading status, active device (`cuda` / `cpu`), and embedding vector dimension.
