# Centralized LLM Gateway (`LLMGateway`)

`LLMGateway` (`src/Gateways/LLMGateway`) is an **ASP.NET Core (.NET 10)** OpenAI-compatible reverse proxy and routing gateway. It decouples AI services such as `Assistant.API` from external provider SDKs, API keys, and rate-limit failures.

---

## Request & Fallback Flow

```mermaid
sequenceDiagram
    participant Agent as "Assistant.API (ChatOpenAI)"
    participant GW as "LLMGateway (:5290)"
    participant P1 as "Primary Provider (e.g. DeepSeek / NVIDIA / OpenRouter)"
    participant P2 as "Fallback Provider (e.g. Ollama / OpenRouter)"

    Agent->>GW: POST /v1/chat/completions (model="reasoning")
    GW->>GW: ResolveTargets("reasoning") -> Target List
    GW->>GW: Inject Bearer API Key from Env
    GW->>P1: POST /chat/completions (rewritten model)
    alt HTTP 429 / 5xx / Network Timeout
        P1-->>GW: Failure Status or Exception
        GW->>P2: Retry with next RouteTarget
        P2-->>GW: HTTP 200 (JSON or SSE Stream)
    else HTTP 200
        P1-->>GW: HTTP 200 (JSON or SSE Stream)
    end
    GW-->>Agent: Forward JSON or Stream text/event-stream
    GW->>GW: Log latency + token usage to Aspire / OpenTelemetry
```

---

## Core Design Principles

- **Single Internal OpenAI-Compatible Surface:** Downstream Python agents use standard `langchain_openai.ChatOpenAI` pointed at `ASSISTANT_LLM_GATEWAY_URL` (`http://localhost:5290/v1` locally or injected dynamically by Aspire) with capability aliases instead of vendor-specific model strings.
- **Centralized Credential Isolation:** External provider keys (`OPENROUTER_API_KEY`, `DEEPSEEK_API_KEY`, `NVIDIA_API_KEY`) live only in `eShop.AppHost/.env` / `LLMGateway` environment variables. AI services never read external LLM secrets.
- **Zero-Buffer SSE Streaming:** When `stream: true`, `LlmProxyService` reads upstream headers first (`HttpCompletionOption.ResponseHeadersRead`) and copies chunks directly to the client response as `text/event-stream`.
- **Observability:** Every non-streaming completion parses the `usage` object and logs `alias`, resolved `provider/model`, elapsed milliseconds, and `prompt + completion = total` tokens to OpenTelemetry / the Aspire Dashboard. Streamed requests log time-to-first-byte (`ttfb`).

---

## Configured Providers & Routing Table

Defined in [`src/Gateways/LLMGateway/appsettings.json`](../src/Gateways/LLMGateway/appsettings.json):

### Upstream Providers
| Key | Base URL | API Key Environment Variable | Notes |
| :--- | :--- | :--- | :--- |
| `openrouter` | `https://openrouter.ai/api/v1` | `OPENROUTER_API_KEY` | Also acts as `DefaultProvider` for explicit model passthrough |
| `deepseek` | `https://api.deepseek.com/v1` | `DEEPSEEK_API_KEY` | Primary provider for `reasoning` |
| `nvidia` | `https://integrate.api.nvidia.com/v1` | `NVIDIA_API_KEY` | Primary providers for `vision` |
| `ollama` | `http://localhost:11434/v1` | *(none)* | Keyless local fallback |

### Logical Route Aliases
| Alias | Ordered Target Chain (`Provider` → `Model`) | Primary Consumers |
| :--- | :--- | :--- |
| `fast` | 1. `openrouter` → `nvidia/nemotron-3.5-lightning:free`<br>2. `ollama` → `qwen3.5:4b` | Lightweight text/chat tasks (`ASSISTANT_DEFAULT_MODEL`) |
| `reasoning` | 1. `deepseek` → `deepseek-chat`<br>2. `ollama` → `qwen3.5:4b` | `SupervisorAgent`, `SearchAgent`, `OutfitAgent` |
| `vision` | 1. `nvidia` → `nvidia/nemotron-3.5-super-vl-120b-a12b`<br>2. `nvidia` → `z-ai/glm-5-3-flash`<br>3. `nvidia` → `stepfun-ai/step-5-preview`<br>4. `openrouter` → `openrouter/free`<br>5. `ollama` → `qwen2.5vl:3b` | `VisionAgent` (multimodal image analysis) |

> **Passthrough Behavior:** If a caller specifies an explicit model ID that does not match a key in `Routes`, `ResolveTargets` forwards it directly to `DefaultProvider` (`openrouter`).

---

## Failure Handling & Timeouts

[`LlmProxyService`](../src/Gateways/LLMGateway/Services/LlmProxyService.cs) applies deterministic failover rules across each `RouteTarget`:

- **Missing Credentials:** If a provider specifies `ApiKeyEnv` and that environment variable is empty, the gateway logs a warning and skips straight to the next target (useful when developing with only a subset of keys or purely offline with Ollama).
- **Retryable Upstream Failures:** HTTP `429` (rate limit), HTTP `>= 500`, `HttpRequestException`, and `TaskCanceledException` trigger a warning log and advance to the next target in the route chain.
- **Non-Retryable Client Errors:** Other `4xx` responses (e.g., malformed payload `400`) are returned immediately without burning fallback quota.
- **Resilience Budgets:** Configured in [`Program.cs`](../src/Gateways/LLMGateway/Program.cs) with `AttemptTimeout = 60s`, `TotalRequestTimeout = 120s`, and `CircuitBreaker.SamplingDuration = 120s`.
