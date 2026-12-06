# LLMGateway

An OpenAI-compatible LLM reverse proxy and routing gateway built with **ASP.NET Core (.NET 10)** and **.NET Aspire**. It centralizes provider credentials, logical model routing, automatic fallbacks, SSE streaming, and token/latency observability across all AI services (`Assistant.API`, vision pipelines, etc.).

---

## Why LLMGateway.API?

- **Single OpenAI-Compatible Interface:** Agents connect to one internal endpoint (`POST /v1/chat/completions`) using logical aliases (`fast`, `reasoning`, `vision`) instead of hardcoding provider SDKs or model IDs.
- **Automatic Provider Fallback:** If the primary provider returns `429 Rate Limit`, `5xx`, or fails to connect, the gateway automatically falls back to the next configured target (e.g., `OpenRouter` → local `Ollama`).
- **Centralized API Key Management:** Provider secrets (such as `OPENROUTER_API_KEY`) live only in `LLMGateway.API` / Aspire environment configuration—downstream agents never touch external API keys.
- **Observability via Aspire:** Logs per-request latency (`ms`), resolved provider/model, and token usage (`prompt_tokens + completion_tokens = total_tokens`), exported through `eShop.ServiceDefaults` OpenTelemetry.
- **SSE Streaming Support:** Passes through `stream: true` (`text/event-stream`) responses chunk-by-chunk without buffering.

---

## Project Structure

```text
LLMGateway/
├── Program.cs                     # ServiceDefaults, Polly resilience timeouts, Minimal API routes
├── appsettings.json               # Provider definitions (OpenRouter, Ollama) & model routing table
├── Options/
│   └── LlmGatewayOptions.cs       # Strongly-typed configuration models (Providers, Routes, RouteTarget)
├── Services/
│   └── LlmProxyService.cs         # Core proxy: alias resolution, Bearer injection, fallback loop, streaming, usage logging
└── Properties/
    └── launchSettings.json        # Local HTTP profile (http://localhost:5290)
```

### Component Breakdown

1. **[appsettings.json](file:///home/mehmet/Desktop/AgenticCommerce/src/Gateways/LLMGateway/appsettings.json)**
   - **`Providers`:** Defines upstream LLM endpoints (`openrouter`, `ollama`) and the environment variable name (`ApiKeyEnv`) holding each provider's API key.
   - **`Routes`:** Maps logical aliases (`fast`, `reasoning`, `vision`) to an ordered fallback list of `{ Provider, Model }` targets.
2. **[LlmGatewayOptions.cs](file:///home/mehmet/Desktop/AgenticCommerce/src/Gateways/LLMGateway/Options/LlmGatewayOptions.cs)**
   - Binds the `LlmGateway` configuration section via `IOptions<LlmGatewayOptions>`.
3. **[Program.cs](file:///home/mehmet/Desktop/AgenticCommerce/src/Gateways/LLMGateway/Program.cs)**
   - Registers `AddServiceDefaults()` (OpenTelemetry, health checks, service discovery) and configures `HttpClient` resilience timeouts (`AttemptTimeout: 60s`, `TotalRequestTimeout: 120s`).
   - Exposes `GET /`, `GET /v1/models`, `POST /v1/chat/completions`, and `/health`.
4. **[LlmProxyService.cs](file:///home/mehmet/Desktop/AgenticCommerce/src/Gateways/LLMGateway/Services/LlmProxyService.cs)**
   - `ResolveTargets(requestedModel)`: Resolves a logical alias from `Routes`, or forwards explicit model IDs to `DefaultProvider`.
   - `ResolveApiKey(provider)`: Reads the provider key from environment variables (skipped for keyless local providers like Ollama).
   - `ForwardChatCompletionsAsync(payload)`: Iterates through fallback targets, rewrites `model`, injects `Authorization: Bearer`, streams SSE or returns JSON, and records telemetry.
   - `LogUsage(...)`: Extracts `usage` token counts and elapsed milliseconds for Aspire Dashboard monitoring.

---

## Endpoints

| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/` | Returns service status and configured route aliases |
| `GET` | `/v1/models` | OpenAI-compatible list of available route aliases |
| `POST` | `/v1/chat/completions` | Proxies chat completion requests (supports `stream: true` and tool calling) |
| `GET` | `/health` | Aspire health check endpoint |

---

## Configuration & Usage

Set `OPENROUTER_API_KEY` in `src/Aspire/eShop.AppHost/.env` (or environment variables), then run via Aspire:

```bash
dotnet run --project src/Aspire/eShop.AppHost
```

Example client call (e.g., from `Assistant.API` using `ChatOpenAI`):

```python
from langchain_openai import ChatOpenAI

llm = ChatOpenAI(
    base_url="http://localhost:5290/v1",
    api_key="internal",
    model="fast",
)
```

