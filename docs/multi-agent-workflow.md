# Multi-Agent Shopping Assistant (`Assistant.API`)

PickWise AI's conversational shopping experience is powered by a **LangGraph** multi-agent workflow inside [`src/Services/AI/Assistant.API`](../src/Services/AI/Assistant.API/app/graph/workflow.py). It handles natural-language product discovery, visual garment analysis, outfit styling, and direct responses behind a single `POST /chat` endpoint.

---

## Graph Architecture

```mermaid
flowchart TD
    Start(("START")) --> Supervisor["supervisor_node"]
    Supervisor -->|"New image present (deterministic) or delegate_to_vision"| Vision["vision_agent_node (VLM)"]
    Vision -->|"vision_analysis stored, image cleared"| Supervisor
    Supervisor -->|"delegate_to_search"| Search["search_agent_node (ReAct)"]
    Supervisor -->|"delegate_to_outfit"| Outfit["outfit_agent_node (ReAct)"]
    Supervisor -->|"Direct reply (FINISH)"| EndNode(("END"))
    Search --> EndNode
    Outfit --> EndNode
```

---

## Shared Graph State

Defined in [`app/graph/state.py`](../src/Services/AI/Assistant.API/app/graph/state.py):

| Field | Reducer / Type | Purpose |
| :--- | :--- | :--- |
| `messages` | `Annotated[list[BaseMessage], add_messages]` | Append-only conversation history |
| `image` | `str \| None` | Optional incoming image (HTTP URL, local path, or base64/data URL), kept separate from text-only LLM history |
| `vision_analysis` | `str \| None` | Structured Turkish product/style description produced by `VisionAgent` |
| `task_instruction` | `str \| None` | Enriched task brief passed from the Supervisor to the selected worker |
| `next_agent` | `str` | Conditional edge target (`vision_agent`, `search_agent`, `outfit_agent`, or `FINISH`) |

---

## Routing & Agent Responsibilities

### 1. Supervisor (`supervisor_node` + `SupervisorAgent`)
- **Deterministic Image Fast-Path:** When `state.get("image")` is populated, [`supervisor_node`](../src/Services/AI/Assistant.API/app/graph/nodes.py) skips an LLM routing round-trip, extracts the latest `HumanMessage` text as focus context, and routes straight to `vision_agent`.
- **Conditional Tool Binding:** [`SupervisorAgent`](../src/Services/AI/Assistant.API/app/agents/supervisor_agent.py) uses the `reasoning` LLM route and binds Pydantic handoff schemas ([`app/schemas/handoffs.py`](../src/Services/AI/Assistant.API/app/schemas/handoffs.py)):
  - `delegate_to_vision(focus)` — exposed **only** when an unanalyzed image is present.
  - `delegate_to_search(query)` — for single-product search, alternatives, or gift discovery.
  - `delegate_to_outfit(request)` — for complementary pieces and full outfit styling.
- **Vision Chaining:** After `vision_agent_node` stores `vision_analysis` and clears `image: None`, control returns to `supervisor_node`. The supervisor sees `[GÖRSEL ANALİZ SONUCU (VisionAgent)]` and decides whether to search for matching products, build an outfit around the item, or answer directly (`FINISH`).

### 2. Vision Agent (`VisionAgent`)
- Uses the `vision` LLM route (`temperature = 0.1`, `max_tokens = 1500`).
- **Image Preprocessing ([`image_loader.py`](../src/Services/AI/Assistant.API/app/helpers/image_loader.py)):**
  1. Loads bytes from a data URL, HTTP(S) URL, local file path, or raw base64 string.
  2. Corrects mobile camera EXIF orientation (`ImageOps.exif_transpose`).
  3. Composites transparent PNGs (`RGBA`/`LA`/`P`) onto a solid white background so dark garments remain legible.
  4. Downscales proportionally (`LANCZOS`) to `ASSISTANT_VISION_MAX_IMAGE_SIZE` (default `768` px) and encodes as JPEG (`ASSISTANT_VISION_JPEG_QUALITY`, default `85`) inside `asyncio.to_thread` to avoid blocking the event loop.
- **Reasoning VLM Compatibility:** If a reasoning-capable VLM returns empty `content`, `VisionAgent` falls back to `additional_kwargs["reasoning_content"]` or `["reasoning"]`.

### 3. Search Agent & Outfit Agent
- Both are standalone LangGraph ReAct agents (`create_react_agent`) running on the `reasoning` route with access to the [`search_products`](../src/Services/AI/Assistant.API/app/tools/search_tools.py) tool.
- **Search Agent** focuses on translating budgets, categories, sizes, gender, and style cues into clean hybrid searches.
- **Outfit Agent** acts as a fashion stylist, calling `search_products` across complementary categories to assemble cohesive outfits using real catalog inventory.

---

## Catalog Grounding, Concurrency & UI Hydration

1. **Live Catalog Color Grounding (`catalog_colors.py`):**
   - Before invoking `search_agent` or `outfit_agent`, `_build_worker_messages` fetches distinct colors from `Catalog.API` (`GET /products/colors`) using a **5-minute TTL in-memory cache** (with a built-in fallback list if `Catalog.API` is unreachable).
   - Colors are injected as `[Katalogdaki Mevcut Renkler]` alongside `[Supervisor Görev Özeti]` so agents pass exact catalog color names into SQL filters rather than inventing unsupported color strings.
2. **Search Concurrency Guard & Auto-Relaxation (`search_tools.py`):**
   - Calls to `Catalog.API POST /products/search` are guarded by `asyncio.Semaphore(2)` to prevent concurrent GPU VRAM contention on `Retrieval.API`.
   - Responses are trimmed via `compact_product` (`product_formatter.py`) to keep agent context lean.
   - If a strict SQL color filter (`colors: [...]`) returns zero results, `search_products` automatically retries once without the color filter and marks `"color_filter_relaxed": True` so the agent can inform the shopper transparently.
3. **Product Card Extraction (`reply_parser.py` & `WebApp`):**
   - Worker prompts instruct agents to append `[PRODUCT_IDS: id1, id2, ...]` at the end of recommendations.
   - [`POST /chat`](../src/Services/AI/Assistant.API/app/endpoints.py) strips that tag with `extract_product_ids` and returns `{ reply, handled_by, product_ids }`.
   - The Angular `Chatbot` component resolves `product_ids` via `ProductService.getProductById` (`forkJoin`) to render interactive product cards directly inside the chat stream.
