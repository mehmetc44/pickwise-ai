# System Architecture & Polyglot Orchestration

**PickWise AI** is a polyglot microservices platform combining **.NET 10**, **Python 3.12**, **Angular 21**, and **PostgreSQL (`pgvector`)** under **.NET Aspire** orchestration. It separates transactional catalog operations, local neural inference, multi-agent conversational orchestration, and external LLM routing into focused services with explicit contracts.

---

## Service Topology

```mermaid
flowchart LR
    User["Shopper Browser"] --> WebApp["WebApp (Angular 21 :4200)"]
    WebApp -->|"REST Catalog & Search"| CatalogAPI["Catalog.API (.NET 10 :5205)"]
    WebApp -->|"POST /chat (Text + Image)"| AssistantAPI["Assistant.API (LangGraph :8010)"]
    User -.->|"Gateway Routes /api/*"| ApiGateway["ApiGateway (YARP :8080)"]
    ApiGateway -->|"Reverse Proxy"| CatalogAPI

    CatalogAPI -->|"EF Core + pgvector + Turkish FTS"| Postgres[("PostgreSQL + pgvector")]
    CatalogAPI -->|"Aspire Service Discovery: /embed, /rerank"| RetrievalAPI["Retrieval.API (FastAPI :8000)"]
    RetrievalAPI -->|"Offline Weights"| Models[("models/ HuggingFace Cache")]

    AssistantAPI -->|"Hybrid Search + Color Lookup"| CatalogAPI
    AssistantAPI -->|"OpenAI-Compatible /v1/chat/completions"| LLMGateway["LLMGateway (.NET 10 :5290)"]
    LangGraphStudio["LangGraph Studio (:2024)"] -.->|"Dev Graph Inspection"| AssistantAPI

    LLMGateway -->|"fast / vision fallback"| OpenRouter["OpenRouter API"]
    LLMGateway -->|"reasoning primary"| DeepSeek["DeepSeek API"]
    LLMGateway -->|"vision primary"| NVIDIA["NVIDIA NIM API"]
    LLMGateway -->|"local fallback"| Ollama["Ollama (:11434)"]

    CatalogAPI -.->|"OTLP Telemetry"| Aspire["Aspire Dashboard"]
    ApiGateway -.->|"OTLP Telemetry"| Aspire
    LLMGateway -.->|"OTLP Telemetry"| Aspire
    AssistantAPI -.->|"Optional Traces"| LangSmith["LangSmith"]
```

---

## Component Responsibilities & Communication

| Component | Runtime / Stack | Default Port | Primary Responsibility | Upstream / Downstream Connections |
| :--- | :--- | :--- | :--- | :--- |
| `eShop.AppHost` | .NET 10 / Aspire | Dashboard | Starts and wires all .NET, Python (`uv`), and Angular processes together | Injects `ConnectionStrings__catalog-db`, service endpoints, and API keys |
| `ApiGateway` | ASP.NET Core / YARP | `8080` | Reverse proxy entry point for external API consolidation | Routes `/api/catalog/*` → `catalog-api` (strips `/api/catalog`), `/api/reviews/*` → `review-api`, `/api/search/*` → `search-api` |
| `LLMGateway` | ASP.NET Core Minimal API | `5290` (local) | Centralized OpenAI-compatible router with alias mapping (`fast`, `reasoning`, `vision`) and automatic failover | Proxies to OpenRouter, DeepSeek, NVIDIA NIM, and local Ollama |
| `Catalog.API` | .NET 10 / EF Core / MediatR | `5205` (local) | Clean Architecture product & category API with 3-stage hybrid search | Queries PostgreSQL (`pgvector` + FTS) and calls `http+https://retrieval-api` via Aspire Service Discovery |
| `Retrieval.API` | Python 3.12 / FastAPI / PyTorch | `8000` | TEI-compatible offline Bi-Encoder (`/embed`) and Cross-Encoder (`/rerank`) inference | Loads weights locally from `models/` (CUDA with CPU fallback) |
| `Assistant.API` | Python 3.12 / FastAPI / LangGraph | `8010` | Multi-agent shopping assistant (Supervisor, Vision, Search, Outfit) | Calls `ASSISTANT_CATALOG_API_URL` (`Catalog.API`) and `ASSISTANT_LLM_GATEWAY_URL` (`LLMGateway/v1`) |
| `langgraph-studio` | `langgraph dev` | `2024` | Interactive graph visualization and step-by-step agent debugging | Shares the `Assistant.API` environment and graph definition |
| `WebApp` | Angular 21 / TypeScript | `4200` | Storefront UI, category mega-menu, hybrid search grid, product detail, and AI chat drawer | Currently calls `Catalog.API` (`:5205`) and `Assistant.API` (`:8010`) directly in local dev |

> **Routing Note:** In the current local development setup, `WebApp` talks directly to `Catalog.API` (`http://localhost:5205/products`) and `Assistant.API` (`http://localhost:8010/chat`), while `ApiGateway` (`:8080`) already configures YARP reverse-proxy routes (`/api/catalog/{**catch-all}`, `/api/reviews/{**catch-all}`, `/api/search/{**catch-all}`) for unified ingress.

---

## .NET Aspire Orchestration & Service Defaults

All local services are coordinated by [`src/Aspire/eShop.AppHost/Program.cs`](../src/Aspire/eShop.AppHost/Program.cs):

- **Mixed-Language Process Management:** .NET projects (`catalog-api`, `api-gateway`, `llm-gateway`) run via `AddProject(...)`, while the Angular frontend (`webapp`) and Python `uv` services (`retrieval-api`, `assistant-api`, `langgraph-studio`) are launched via `AddExecutable(...)` with `--offline` for `uv` so virtual environments resolve cleanly without network checks.
- **Dynamic Environment Injection:** `eShop.AppHost` loads `.env` from its build output directory (`CopyToOutputDirectory="PreserveNewest"`) and injects `ASSISTANT_CATALOG_API_URL`, `ASSISTANT_LLM_GATEWAY_URL`, provider API keys (`OPENROUTER_API_KEY`, `DEEPSEEK_API_KEY`, `NVIDIA_API_KEY`), and optional LangSmith variables (`LANGCHAIN_TRACING_V2`, `LANGCHAIN_API_KEY`, `LANGCHAIN_ENDPOINT`, `LANGCHAIN_PROJECT`) into downstream services.
- **Shared Cross-Cutting Defaults (`eShop.ServiceDefaults`):** Calling `builder.AddServiceDefaults()` in [`Extensions.cs`](../src/Aspire/eShop.ServiceDefaults/Extensions.cs) registers:
  - **OpenTelemetry:** ASP.NET Core, `HttpClient`, and runtime metrics/traces plus structured logging exported via OTLP when `OTEL_EXPORTER_OTLP_ENDPOINT` is set.
  - **Health Probes:** `MapDefaultEndpoints()` exposes `/health` (full readiness checks) and `/alive` (filtered by the `"live"` tag).
  - **Service Discovery:** Resolves logical service names such as `http+https://retrieval-api` without hardcoded ports in C# application code.

---

## Resilience & Timeout Layering

`eShop.ServiceDefaults` attaches `AddStandardResilienceHandler()` globally to all `.NET` `HttpClient` instances. Because GPU Cross-Encoder reranking (`Retrieval.API`) and multi-turn/reasoning LLM calls (`LLMGateway`) can legitimately take tens of seconds, default short Polly timeouts would otherwise stack and prematurely abort valid requests.

Both [`Catalog.API/Program.cs`](../src/Services/Catalog/Catalog.API/Program.cs) (for `IRetrievalClient`) and [`LLMGateway/Program.cs`](../src/Gateways/LLMGateway/Program.cs) (for `LlmProxyService`) explicitly clear the default pipeline and configure tuned thresholds:

1. Call `.RemoveAllResilienceHandlers()` to prevent nested/stacked default timeouts.
2. Set `HttpClient.Timeout = 120s`.
3. Configure `.AddStandardResilienceHandler(...)` with:
   - `AttemptTimeout.Timeout = 60s`
   - `TotalRequestTimeout.Timeout = 120s`
   - `CircuitBreaker.SamplingDuration = 120s`

---

## Deep-Dive Guides

- [Three-Stage Hybrid Search](hybrid-search.md)
- [Multi-Agent Shopping Assistant](multi-agent-workflow.md)
- [Centralized LLM Gateway](llm-gateway.md)
- [Catalog Data Model & Clean Architecture](data-model.md)
- [Local Development & Offline Models](development-and-models.md)
