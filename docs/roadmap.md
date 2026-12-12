# PickWise AI Roadmap & Evolution

This document summarizes the platform's evolution from an earlier single-workspace Python prototype into the current `.NET Aspire` microservices architecture, along with planned capabilities.

---

## Repository Evolution

| Area | Legacy Prototype (`archive/`) | Current Platform (`src/`) |
| :--- | :--- | :--- |
| **Orchestration** | `archive/run.py` launching Python processes | `.NET Aspire` (`eShop.AppHost`) with Service Discovery, OpenTelemetry, and health probes |
| **Catalog Backend** | Python FastAPI (`archive/catalog-api`) | .NET 10 Clean Architecture (`Catalog.API` + EF Core + MediatR + Mapster + `pgvector` + Turkish FTS + RRF) |
| **AI Inference** | Embedded inside catalog/shared modules | Dedicated TEI-compatible `Retrieval.API` (`POST /embed`, `POST /rerank`) with local `models/` cache |
| **LLM Routing** | Direct provider calls per agent | Centralized `LLMGateway` (`/v1/chat/completions`, aliases, automatic multi-provider fallback, token telemetry) |
| **Assistant** | `archive/assistant-api` + `archive/mcp-server` | `Assistant.API` LangGraph Supervisor + Vision + Search + Outfit workflow |
| **Storefront** | Static HTML/CSS/JS (`archive/frontend`) | Angular 21 SPA (`WebApp`) with mega-menu navigation, variant switching, pagination, and multimodal chat drawer |

---

## Planned & In-Progress Capabilities

1. **Unified Gateway Routing:**
   - Route all `WebApp` and external traffic consistently through `ApiGateway` (YARP) rather than direct service ports.
   - Add dedicated gateway routes for `Assistant.API` alongside the existing `/api/catalog/*`, `/api/reviews/*`, and `/api/search/*` YARP configurations.
2. **Review Service & Summarization (`review-api`):**
   - `ApiGateway` already defines `review-route` (`/api/reviews/{**catch-all}` → `review-cluster`). Implementing the dedicated review service will enable customer review ingestion and AI-generated pros/cons summaries.
3. **Visual Embeddings & Similarity Search (`models/vision/`):**
   - Extend `Retrieval.API` and `Catalog` schema beyond text-driven VLM analysis (`VisionAgent` → `SearchAgent`) to support direct image-to-image vector retrieval (`models/vision/`).
4. **Virtual Try-On:**
   - Preview selected garments on user-uploaded photos inside the storefront and assistant experience.
5. **Catalog Ingestion Pipeline Modernization:**
   - Port/modernize the scraping, `UPSERT`, and incremental `content_hash`-based embedding pipeline (previously in `archive/catalog-ingestor/`) into the active `.NET` / Python platform workflow.
