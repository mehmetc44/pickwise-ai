namespace LLMGateway.Services;

using System.Diagnostics;
using System.Net.Http.Headers;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using LLMGateway.Options;
using Microsoft.Extensions.Options;

public class LlmProxyService
{
    private readonly HttpClient _httpClient;
    private readonly LlmGatewayOptions _options;
    private readonly ILogger<LlmProxyService> _logger;

    public LlmProxyService(
        HttpClient httpClient,
        IOptions<LlmGatewayOptions> options,
        ILogger<LlmProxyService> logger)
    {
        _httpClient = httpClient;
        _options = options.Value;
        _logger = logger;
    }

    public async Task<IResult> ForwardChatCompletionsAsync(JsonObject payload, CancellationToken cancellationToken)
    {
        var requestedModel = payload["model"]?.GetValue<string>() ?? "fast";
        var isStream = payload["stream"]?.GetValue<bool>() ?? false;
        var targets = ResolveTargets(requestedModel);

        if (targets.Count == 0)
        {
            return Results.BadRequest(new { error = $"No provider route configured for model '{requestedModel}'." });
        }

        string? lastErrorBody = null;
        int lastStatusCode = 502;

        foreach (var target in targets)
        {
            if (!_options.Providers.TryGetValue(target.Provider, out var provider) ||
                string.IsNullOrWhiteSpace(provider.BaseUrl))
            {
                continue;
            }

            var apiKey = ResolveApiKey(provider);
            if (!string.IsNullOrWhiteSpace(provider.ApiKeyEnv) && string.IsNullOrWhiteSpace(apiKey))
            {
                _logger.LogWarning("Skipping provider {Provider}: env var {EnvVar} is not set.", target.Provider, provider.ApiKeyEnv);
                continue;
            }

            var sw = Stopwatch.StartNew();
            var clonedPayload = (JsonObject)payload.DeepClone();
            clonedPayload["model"] = target.Model;

            var endpoint = $"{provider.BaseUrl.TrimEnd('/')}/chat/completions";
            using var req = new HttpRequestMessage(HttpMethod.Post, endpoint)
            {
                Content = new StringContent(clonedPayload.ToJsonString(), Encoding.UTF8, "application/json")
            };

            if (!string.IsNullOrWhiteSpace(apiKey))
            {
                req.Headers.Authorization = new AuthenticationHeaderValue("Bearer", apiKey);
            }

            try
            {
                var completionOption = isStream
                    ? HttpCompletionOption.ResponseHeadersRead
                    : HttpCompletionOption.ResponseContentRead;

                var resp = await _httpClient.SendAsync(req, completionOption, cancellationToken);

                if ((int)resp.StatusCode == 429 || (int)resp.StatusCode >= 500)
                {
                    lastStatusCode = (int)resp.StatusCode;
                    lastErrorBody = await resp.Content.ReadAsStringAsync(cancellationToken);
                    _logger.LogWarning(
                        "Provider {Provider} ({Model}) returned HTTP {Status} in {ElapsedMs}ms; trying fallback if available.",
                        target.Provider, target.Model, lastStatusCode, sw.ElapsedMilliseconds);
                    resp.Dispose();
                    continue;
                }

                if (!resp.IsSuccessStatusCode)
                {
                    var errBody = await resp.Content.ReadAsStringAsync(cancellationToken);
                    resp.Dispose();
                    return Results.Content(errBody, "application/json", Encoding.UTF8, (int)resp.StatusCode);
                }

                if (isStream)
                {
                    _logger.LogInformation(
                        "LLM stream started | alias={Alias} -> {Provider}/{Model} | ttfb={ElapsedMs}ms",
                        requestedModel, target.Provider, target.Model, sw.ElapsedMilliseconds);

                    var stream = await resp.Content.ReadAsStreamAsync(cancellationToken);
                    return Results.Stream(async output =>
                    {
                        using (resp)
                        await using (stream)
                        {
                            await stream.CopyToAsync(output, cancellationToken);
                        }
                    }, "text/event-stream");
                }

                var jsonText = await resp.Content.ReadAsStringAsync(cancellationToken);
                resp.Dispose();

                LogUsage(requestedModel, target, sw.ElapsedMilliseconds, jsonText);
                return Results.Content(jsonText, "application/json", Encoding.UTF8, (int)resp.StatusCode);
            }
            catch (Exception ex) when (ex is HttpRequestException or TaskCanceledException)
            {
                lastStatusCode = 502;
                lastErrorBody = ex.Message;
                _logger.LogWarning(ex, "Provider {Provider} ({Model}) failed; trying fallback.", target.Provider, target.Model);
            }
        }

        return Results.Json(
            new { error = "All LLM providers failed.", status = lastStatusCode, detail = lastErrorBody },
            statusCode: lastStatusCode);
    }

    private List<RouteTarget> ResolveTargets(string requestedModel)
    {
        if (_options.Routes.TryGetValue(requestedModel, out var configured) && configured.Count > 0)
        {
            return configured;
        }

        // Direct passthrough to default provider when an explicit model ID is sent
        return [new RouteTarget { Provider = _options.DefaultProvider, Model = requestedModel }];
    }

    private static string? ResolveApiKey(ProviderOptions provider)
    {
        if (!string.IsNullOrWhiteSpace(provider.ApiKey))
        {
            return provider.ApiKey;
        }
        return string.IsNullOrWhiteSpace(provider.ApiKeyEnv)
            ? null
            : Environment.GetEnvironmentVariable(provider.ApiKeyEnv);
    }

    private void LogUsage(string alias, RouteTarget target, long elapsedMs, string jsonText)
    {
        try
        {
            using var doc = JsonDocument.Parse(jsonText);
            if (doc.RootElement.TryGetProperty("usage", out var usage))
            {
                var promptTokens = usage.TryGetProperty("prompt_tokens", out var p) ? p.GetInt32() : 0;
                var completionTokens = usage.TryGetProperty("completion_tokens", out var c) ? c.GetInt32() : 0;
                var totalTokens = usage.TryGetProperty("total_tokens", out var t) ? t.GetInt32() : 0;

                _logger.LogInformation(
                    "LLM call | alias={Alias} -> {Provider}/{Model} | {ElapsedMs}ms | tokens={Prompt}+{Completion}={Total}",
                    alias, target.Provider, target.Model, elapsedMs, promptTokens, completionTokens, totalTokens);
                return;
            }
        }
        catch (JsonException)
        {
            // Ignore usage parsing errors
        }

        _logger.LogInformation("LLM call | alias={Alias} -> {Provider}/{Model} | {ElapsedMs}ms", alias, target.Provider, target.Model, elapsedMs);
    }
}
