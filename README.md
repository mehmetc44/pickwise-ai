# PickWise AI

**PickWise AI** is an AI-native e-commerce platform that replaces rigid keyword-only search bars with conversational, visual, and style-aware shopping experiences. Instead of forcing shoppers to translate their intent into exact catalog keywords, PickWise understands natural-language constraints, analyzes uploaded product images, curates outfit combinations, and grounds every recommendation in live catalog inventory.

Built as a polyglot microservices system orchestrated with **.NET Aspire (.NET 10)**, the platform combines a Clean Architecture .NET catalog backend, a three-stage hybrid neural search pipeline, a centralized OpenAI-compatible LLM routing gateway, a **LangGraph** multi-agent shopping assistant, and an **Angular 21** storefront.

---

## Key Capabilities

### Multi-Agent Shopping Assistant (`Assistant.API`)
Powered by **LangGraph**, the assistant uses a Supervisor pattern to route and chain specialized agents per turn:
- **Supervisor Agent:** Evaluates conversation context and image state, handling simple interactions directly or delegating to specialized workers.
- **Vision Agent:** Analyzes user-uploaded photos using Vision-Language Models (VLMs) to extract structured garment/product attributes (category, color, cut, fabric, style) for downstream search or styling.
- **Search Agent:** Translates natural-language shopping intents (budget, gender, category, size, multi-color filters, style) into structured catalog queries.
- **Outfit Agent:** Acts as a styling advisor that recommends complementary pieces and builds complete outfits grounded in real catalog products.

### Three-Stage Hybrid Product Search (`Catalog.API` + `Retrieval.API`)
Product discovery combines semantic understanding, exact lexical matching, and neural reranking:
1. **Semantic Vector Retrieval:** Encodes queries into 768-dimensional multilingual e-commerce embeddings (`Trendyol/TY-ecomm-embed-multilingual-base-v1.2.0`) and runs cosine similarity search in PostgreSQL (`pgvector`) alongside hard SQL filters (category, gender, size, multi-color, price range).
2. **Lexical Fusion:** Merges vector candidates with PostgreSQL Full-Text Search using Weighted Reciprocal Rank Fusion (RRF), supporting `balanced`, `exact`, and `semantic` search modes.
3. **Cross-Encoder Reranking:** Rescores top candidates with `Trendyol/TY-ecomm-asure-relevance` served locally through a TEI-compatible FastAPI inference service (`Retrieval.API`).

### Centralized LLM Gateway (`LLMGateway`)
Provides a single internal OpenAI-compatible interface (`POST /v1/chat/completions`) for all AI services:
- **Logical Model Aliases:** Agents target capability tiers (`fast`, `reasoning`, `vision`) rather than hardcoding provider SDKs or vendor model IDs.
- **Automatic Multi-Provider Fallback:** Automatically fails over across configured providers (OpenRouter, DeepSeek, NVIDIA NIM, and local Ollama).
- **Streaming & Governance:** Supports chunk-by-chunk SSE streaming, centralizes API keys in gateway/Aspire configuration, and emits token usage and latency metrics via OpenTelemetry.

### Modern Storefront & AI Chat UX (`WebApp`)
An **Angular 21** storefront designed around both traditional browsing and AI-assisted discovery:
- Hierarchical category navigation with a multi-column mega-menu drawer.
- Hybrid search listing with pagination and product detail pages with color/size variant switching.
- Integrated AI chatbot drawer supporting text prompts, image uploads for visual search, and clickable product recommendation cards.

### Unified Orchestration & Observability (`.NET Aspire`)
`eShop.AppHost` launches the .NET APIs, Python (`uv`) AI services, LangGraph Studio, and the Angular client together with service discovery, HTTP resilience timeouts, health checks, and OpenTelemetry logs/traces in the Aspire Dashboard (with optional LangSmith tracing).

---

## Platform Components

| Component | Stack | Role |
| :--- | :--- | :--- |
| `eShop.AppHost` | .NET 10 / Aspire | Local orchestration, service discovery, environment injection, and telemetry dashboard |
| `ApiGateway` | ASP.NET Core / YARP | Reverse proxy entry point (`:8080`) for external API traffic |
| `LLMGateway` | ASP.NET Core | OpenAI-compatible LLM routing, multi-provider fallback, and usage telemetry (`:5290` local) |
| `Catalog.API` | .NET 10 / EF Core / MediatR / Mapster | Clean Architecture catalog service managing products, variants, categories, and hybrid search over PostgreSQL + `pgvector` |
| `Retrieval.API` | Python 3.12 / FastAPI / PyTorch | Offline GPU/CPU inference service (`:8000`) for `/embed` and `/rerank` |
| `Assistant.API` | Python 3.12 / FastAPI / LangGraph | Multi-agent conversational, visual, and outfit assistant (`:8010`) + LangGraph Studio (`:2024`) |
| `WebApp` | Angular 21 / TypeScript | Customer-facing e-commerce storefront and integrated AI shopping assistant (`:4200`) |

---

## Repository Structure

```text
pickwise-ai/
├── src/
│   ├── Aspire/
│   │   ├── eShop.AppHost/          # .NET Aspire orchestrator
│   │   └── eShop.ServiceDefaults/    # Shared OpenTelemetry, health checks & resilience defaults
│   ├── Gateways/
│   │   ├── ApiGateway/               # YARP reverse proxy
│   │   └── LLMGateway/               # OpenAI-compatible multi-provider LLM router
│   ├── Services/
│   │   ├── Catalog/
│   │   │   ├── Catalog.Domain/       # Entities, value objects & repository contracts
│   │   │   ├── Catalog.Application/  # MediatR queries, hybrid search logic & DTOs
│   │   │   ├── Catalog.Infrastructure/ # EF Core, pgvector/FTS queries & Retrieval HTTP client
│   │   │   └── Catalog.API/          # Minimal API endpoints & Swagger
│   │   └── AI/
│   │       ├── Assistant.API/        # LangGraph Supervisor, Vision, Search & Outfit agents
│   │       └── Retrieval.API/        # Local Bi-Encoder embedding & Cross-Encoder reranking API
│   └── Clients/
│       └── WebApp/                   # Angular 21 storefront & AI chat UI
├── models/                           # Local offline HuggingFace weights (gitignored)
├── research/                         # Retrieval evaluation harness (golden_queries.json) & VLM experiments
└── archive/                          # Earlier Python-only prototype preserved for reference
```

---

## Tech Stack

- **Orchestration & Gateways:** .NET 10, .NET Aspire, YARP, ASP.NET Core Minimal APIs
- **Backend & Data:** Clean Architecture, Entity Framework Core, MediatR, Mapster, PostgreSQL, `pgvector`
- **AI & Search:** Python 3.12, `uv`, FastAPI, LangGraph, LangChain, PyTorch, HuggingFace Transformers / Sentence-Transformers, OpenRouter, DeepSeek, NVIDIA NIM, Ollama
- **Frontend:** Angular 21, TypeScript, RxJS
- **Observability:** OpenTelemetry (Aspire Dashboard), LangGraph Studio, LangSmith (optional)

---

## Getting Started

### Prerequisites
- **.NET 10 SDK** (`10.0.302` per `global.json`) and **.NET Aspire**
- **Python 3.12** and **`uv`**
- **Node.js** and **`npm`**
- **PostgreSQL** with the **`pgvector`** extension enabled
- *(Optional)* CUDA-capable GPU for `Retrieval.API` (or set `RETRIEVAL_DEVICE=cpu`)
- *(Optional)* Local **Ollama** instance for local LLM fallback

### 1. Configure Environment Variables
Create `src/Aspire/eShop.AppHost/.env` with your PostgreSQL connection string, LLM provider keys, and optional LangSmith configuration:

```env
ConnectionStrings__catalog-db="Host=localhost;Port=5432;Database=catalogdb;Username=postgres;Password=your_password"
OPENROUTER_API_KEY=your_openrouter_key
DEEPSEEK_API_KEY=your_deepseek_key
NVIDIA_API_KEY=your_nvidia_key

# Optional LangSmith tracing
LANGCHAIN_TRACING_V2=false
LANGCHAIN_API_KEY=
LANGCHAIN_ENDPOINT=https://api.smith.langchain.com
LANGCHAIN_PROJECT=pickwise-assistant
```

If running services standalone or overriding defaults, copy the `.env.example` files to `.env` inside:
- `src/Services/Catalog/Catalog.API/`
- `src/Services/AI/Retrieval.API/`
- `src/Services/AI/Assistant.API/`

Ensure local HuggingFace model weights are present under `models/` (see [models/README.md](models/README.md)).

### 2. Install Python & Frontend Dependencies

```bash
# Python AI services
(cd src/Services/AI/Retrieval.API && uv sync)
(cd src/Services/AI/Assistant.API && uv sync)

# Angular storefront
(cd src/Clients/WebApp && npm install)
```

### 3. Run the Platform with .NET Aspire

```bash
aspire run
# or:
dotnet run --project src/Aspire/eShop.AppHost
```

Aspire starts all .NET, Python, and Angular services together and launches the Aspire Dashboard with live endpoints, structured logs, and distributed traces.

---

## Documentation

### Architecture & Design Guides
- [System Architecture & Polyglot Orchestration](docs/architecture.md)
- [Three-Stage Hybrid Product Search](docs/hybrid-search.md)
- [Multi-Agent Shopping Assistant](docs/multi-agent-workflow.md)
- [Centralized LLM Gateway](docs/llm-gateway.md)
- [Catalog Data Model & Clean Architecture](docs/data-model.md)
- [Local Development, Offline Models & Operations](docs/development-and-models.md)
- [Roadmap & Evolution](docs/roadmap.md)

### Module READMEs
- [LLMGateway](src/Gateways/LLMGateway/README.md)
- [Retrieval.API](src/Services/AI/Retrieval.API/README.md)
- [Local AI Models](models/README.md)
- [Research & Retrieval Evaluation](research/README.md)
