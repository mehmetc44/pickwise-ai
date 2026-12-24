# Multi-Agent Shopping Assistant (`Assistant.API`)

PickWise AI's conversational shopping experience is powered by a lean **LangGraph** workflow inside [`src/Services/AI/Assistant.API`](../src/Services/AI/Assistant.API/app/graph/workflow.py). It uses **deterministic modality routing** (zero LLM routing overhead) and a **unified central `ShoppingAgent`** to handle direct Q&A, hybrid product search, variant/stock lookups, multi-item outfit styling, and visual follow-ups behind a single `POST /chat` endpoint.

---

## Graph Architecture

```mermaid
flowchart TD
    Start(("START")) -->|"state.image present (route_entry, 0 LLM calls)"| Vision["vision_agent_node (VLM)"]
    Start -->|"text-only (route_entry, 0 LLM calls)"| Shopping["shopping_agent_node (ReAct)"]
    Vision -->|"vision_analysis stored, image cleared"| Shopping
    Shopping -->|"reply + product_ids, vision_analysis cleared"| EndNode(("END"))
```

---

## Shared Graph State

Defined in [`app/graph/state.py`](../src/Services/AI/Assistant.API/app/graph/state.py):

| Field | Reducer / Type | Purpose |
| :--- | :--- | :--- |
| `messages` | `Annotated[list[BaseMessage], add_messages]` | Append-only conversation history |
| `image` | `str \| None` | Optional incoming image (HTTP URL, local path, or base64/data URL), kept separate from text-only LLM history |
| `vision_analysis` | `str \| None` | Structured Turkish product/style description produced by `VisionAgent` for the current turn; cleared after `ShoppingAgent` consumes it |

---

## Routing & Agent Responsibilities

### 1. Deterministic Entry Routing (`route_entry`)
- When `state.get("image")` is populated, [`route_entry`](../src/Services/AI/Assistant.API/app/graph/nodes.py) routes straight to `vision_agent` with **zero LLM routing calls**.
- For text-only turns, `route_entry` goes straight to `shopping_agent`, saving one full LLM round-trip compared to a separate Supervisor agent.

### 2. Vision Agent (`VisionAgent`)
- Uses the `vision` LLM route (`temperature = 0.1`, `max_tokens = 1500`).
- Focus prompt is derived deterministically from the latest `HumanMessage` (`_build_vision_focus`).
- **Image Preprocessing ([`image_loader.py`](../src/Services/AI/Assistant.API/app/helpers/image_loader.py)):**
  1. Loads bytes from a data URL, HTTP(S) URL, local file path, or raw base64 string.
  2. Corrects mobile camera EXIF orientation (`ImageOps.exif_transpose`).
  3. Composites transparent PNGs (`RGBA`/`LA`/`P`) onto a solid white background so dark garments remain legible.
  4. Downscales proportionally (`LANCZOS`) to `ASSISTANT_VISION_MAX_IMAGE_SIZE` (default `768` px) and encodes as JPEG (`ASSISTANT_VISION_JPEG_QUALITY`, default `85`) inside `asyncio.to_thread` to avoid blocking the event loop.
- **Reasoning VLM Compatibility:** If a reasoning-capable VLM returns empty `content`, `VisionAgent` falls back to `additional_kwargs["reasoning_content"]` or `["reasoning"]`.
- After storing `vision_analysis` and clearing `image: None`, the graph transitions directly to `shopping_agent`.

### 3. Unified Shopping Agent (`ShoppingAgent`)
- Standalone LangGraph ReAct agent (`create_react_agent`) equipped with:
  - [`search_products`](../src/Services/AI/Assistant.API/app/tools/search_tools.py): Hybrid search (`pgvector` + Turkish FTS/RRF + Cross-Encoder) with agent-selected `search_mode` (`balanced`, `exact`, `semantic`) and SQL filters (`colors`, `gender`, `size`, `min_price`, `max_price`).
  - [`get_product_details`](../src/Services/AI/Assistant.API/app/tools/search_tools.py): Single-call lookup returning all color variants, sizes, prices, availability, and real `productId` values.
- Handles:
  - Direct replies (greetings, thanks, zero-clue vague requests, or pure Q&A about an uploaded image's analysis) with **no tool call**.
  - Single-product discovery and filter extraction.
  - Multi-turn variant/stock/fabric follow-ups (carrying IDs from `[PRODUCT_IDS: ...]` and handling obvious Turkish typos like *"girisi"* → *"grisi"*).
  - Multi-piece outfit styling via separate parallel `search_products` calls (never jamming multiple categories into one query).
- Clears `vision_analysis: None` after consuming it so stale image context never leaks into later turns.

---

## Catalog Grounding, Concurrency & UI Hydration

1. **Live Catalog Color Grounding (`catalog_colors.py`):**
   - Before invoking `shopping_agent`, `_build_shopping_messages` fetches distinct colors from `Catalog.API` (`GET /products/colors`) using a **5-minute TTL in-memory cache** (with a built-in fallback list if `Catalog.API` is unreachable).
   - Colors are injected as `[Katalogdaki Mevcut Renkler]` (alongside `[GÖRSEL ANALİZ SONUCU (VisionAgent)]` when present) so the agent passes exact catalog color names into SQL filters.
2. **Search Concurrency Guard & Auto-Relaxation (`search_tools.py`):**
   - Calls to `Catalog.API POST /products/search` are guarded by `asyncio.Semaphore(2)` to prevent concurrent GPU VRAM contention on `Retrieval.API`.
   - Responses are trimmed via `compact_product` (`product_formatter.py`) to keep agent context lean.
   - If a strict SQL color filter (`colors: [...]`) returns zero results, `search_products` automatically retries once without the color filter (preserving `searchMode`, `gender`, `size`, and price bounds) and marks `"color_filter_relaxed": True` so the agent informs the shopper transparently without retrying.
3. **Product Card Extraction (`reply_parser.py` & `WebApp`):**
   - `SHOPPING_SYSTEM_PROMPT` instructs the agent to append `[PRODUCT_IDS: id1, id2, ...]` at the end of recommendations (and omit it when no product fits).
   - [`POST /chat`](../src/Services/AI/Assistant.API/app/endpoints.py) strips that tag with `extract_product_ids` and returns `{ reply, handled_by: "shopping_agent", product_ids }`.
   - The Angular `Chatbot` component resolves `product_ids` via `ProductService.getProductById` (`forkJoin`) to render interactive product cards directly inside the chat stream.

> **Future Domain Split:** New non-catalog domains (such as order tracking, shipping, returns, or cart/checkout writes) should be added as separate specialized agents (e.g., `OrderSupportAgent`) behind a lightweight entry router once those toolsets are introduced.
