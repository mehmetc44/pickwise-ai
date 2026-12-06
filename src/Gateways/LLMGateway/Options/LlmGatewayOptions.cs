namespace LLMGateway.Options;

public class LlmGatewayOptions
{
    public const string SectionName = "LlmGateway";

    public string DefaultProvider { get; set; } = "openrouter";
    public Dictionary<string, ProviderOptions> Providers { get; set; } = new(StringComparer.OrdinalIgnoreCase);
    public Dictionary<string, List<RouteTarget>> Routes { get; set; } = new(StringComparer.OrdinalIgnoreCase);
}

public class ProviderOptions
{
    public string BaseUrl { get; set; } = string.Empty;
    public string ApiKeyEnv { get; set; } = string.Empty;
    public string? ApiKey { get; set; }
}

public class RouteTarget
{
    public string Provider { get; set; } = string.Empty;
    public string Model { get; set; } = string.Empty;
}

