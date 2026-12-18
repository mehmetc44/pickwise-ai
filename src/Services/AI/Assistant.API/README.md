# Assistant.API

Multi-agent shopping assistant service built with FastAPI and LangGraph, routing all LLM calls through `LLMGateway` and querying `Catalog.API` for hybrid search and variant lookups.

## Architecture Overview

- **`SupervisorAgent`**: Routes user requests via `bind_tools` (`delegate_to_vision`, `delegate_to_search`, `delegate_to_outfit`) or responds directly when no catalog call is needed. New image uploads are deterministically routed to `vision_agent`.
- **`VisionAgent`**: Resizes uploaded images (via Pillow) and extracts a structured fashion/product summary stored as `vision_analysis` without polluting text-only LLM history with raw image URLs or base64 payloads.
- **`SearchAgent`**: ReAct agent equipped with `search_products` (hybrid search + SQL filters) and `get_product_details` (single-call color/size/stock variant lookup).
- **`OutfitAgent`**: Styling ReAct agent that runs per-piece `search_products` calls to build cohesive multi-item outfits.

## Folder Structure

```text
app/
├── main.py          # FastAPI entry point, CORS, and router registration
├── endpoints.py     # HTTP routes (/, /health, /chat)
├── config.py        # Settings loaded from .env (ASSISTANT_* prefix)
├── agents/          # SupervisorAgent, VisionAgent, SearchAgent, OutfitAgent, and LLM client factory
├── dtos/            # Request / response Pydantic DTOs (ChatRequest, ChatResponse)
├── graph/           # LangGraph State, nodes, and workflow builders
├── helpers/         # Filter normalizer, product formatters, image loader, catalog color cache, reply parser
├── prompts/         # System prompts for supervisor, vision, search, and outfit agents
├── schemas/         # Pydantic handoff tool schemas for supervisor routing
└── tools/           # LangChain tools calling Catalog.API (search_products, get_product_details)
```

## Conversation Memory & Checkpointers

`app/graph/workflow.py` exposes two compiled graphs:

- **`chat_graph`** (`use_checkpointer=True`): Uses LangGraph `MemorySaver()` keyed by `thread_id` for multi-turn memory in FastAPI `POST /chat`. History sent to LLMs is trimmed via `max_history_messages`.
- **`assistant_graph`** (`use_checkpointer=False`): Checkpointer-free graph exported for LangGraph Studio (which manages its own persistence).

## Tools

- **`search_products(query, colors, gender, size, min_price, max_price)`**: Calls `POST /products/search` on `Catalog.API` under an `asyncio.Semaphore(2)` concurrency guard. Normalizes `gender`, `size`, and price bounds via `app/helpers/filter_normalizer.py`. When strict SQL color matching yields zero results, it automatically relaxes **only** `colors` (preserving gender/size/price) and returns `color_filter_relaxed: true`, `requested_colors`, and `note`.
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
  "handled_by": "search_agent",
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
