# Assistant.API

Conversational shopping and styling assistant service built with FastAPI and LangGraph, routing all LLM calls through `LLMGateway` and querying `Catalog.API` for hybrid search and variant lookups.

## Architecture Overview

To eliminate unnecessary routing LLM calls and duplicate tool prompts, the workflow uses a lean 2-node architecture:

- **Deterministic Entry Router (`route_entry`)**: Pure Python check (`state.get("image")`, **0 LLM calls**) sending image turns to `vision_agent` and text turns directly to `shopping_agent`.
- **`VisionAgent`**: Resizes uploaded images (via Pillow) and extracts a structured fashion/product summary stored as `vision_analysis` for the current turn without polluting text-only LLM history with raw image URLs or base64 payloads.
- **`ShoppingAgent`**: Unified central ReAct agent equipped with `search_products` (hybrid search + SQL filters + `search_mode`) and `get_product_details` (single-call color/size/stock variant lookup). Handles direct greetings, product discovery, variant/stock checks, multi-call outfit planning, and vision follow-ups in one place.

## Folder Structure

```text
app/
├── main.py          # FastAPI entry point, CORS, and router registration
├── endpoints.py     # HTTP routes (/, /health, /chat)
├── config.py        # Settings loaded from .env (ASSISTANT_* prefix)
├── agents/          # VisionAgent, ShoppingAgent, and LLM client factory
├── dtos/            # Request / response Pydantic DTOs (ChatRequest, ChatResponse)
├── graph/           # LangGraph State, nodes (route_entry, vision, shopping), and workflow builders
├── helpers/         # Filter normalizer, product formatters, image loader, catalog color cache, reply parser
├── prompts/         # System prompts for vision and unified shopping agents
├── schemas/         # Shared Pydantic schema package
└── tools/           # LangChain tools calling Catalog.API (search_products, get_product_details)
```

## Conversation Memory & Checkpointers

`app/graph/workflow.py` exposes two compiled graphs:

- **`chat_graph`** (`use_checkpointer=True`): Uses LangGraph `MemorySaver()` keyed by `thread_id` for multi-turn memory in FastAPI `POST /chat`. History sent to LLMs is trimmed via `max_history_messages`.
- **`assistant_graph`** (`use_checkpointer=False`): Checkpointer-free graph exported for LangGraph Studio (which manages its own persistence).

## Tools

- **`search_products(query, search_mode, category, colors, gender, size, min_price, max_price)`**: Calls `POST /products/search` on `Catalog.API` under an `asyncio.Semaphore(2)` concurrency guard. Supports `search_mode` (`balanced` default, `exact`, `semantic`) forwarded as `searchMode`, optional `category` grounded in `[Katalogdaki Mevcut Kategoriler]` (5-minute TTL cache from `GET /categories?includeSub=true`), and normalizes `search_mode`, `gender`, `size`, and price bounds via `app/helpers/filter_normalizer.py`. Progressively relaxes `colors` first and then `category` (preserving gender/size/price) if strict filters yield zero results.
- **`get_product_details(product_id)`**: Calls `GET /products/{id}` on `Catalog.API` and returns compact metadata alongside all color variants, each variant's sizes, price, availability, and exact `productId`.

## Endpoints

- **`GET /`** -> Redirects directly to Swagger UI (`/docs`).
- **`GET /health`** -> Returns `{"status": "ok"}`.
- **`POST /chat`** -> Runs `chat_graph` with multi-turn `thread_id` support (auto-generates a UUID if omitted).

Example request:

```json
{
  "message": "Erkek siyah XL mont 1500 TL altı",
  "image": null,
  "thread_id": null
}
```

Example response:

```json
{
  "thread_id": "2c6b9c8e-...",
  "reply": "...",
  "handled_by": "shopping_agent",
  "product_ids": ["4229030"]
}
```

## Running Locally

```bash
cd src/Services/AI/Assistant.API
uv sync
uv run uvicorn app.main:app --port 8010 --reload
```

To inspect the workflow in LangGraph Studio:

```bash
uv run langgraph dev
```
