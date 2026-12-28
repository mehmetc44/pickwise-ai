using System.Text.Json.Nodes;
using LLMGateway.Options;
using LLMGateway.Services;
using Microsoft.Extensions.Http.Resilience;
using Microsoft.Extensions.Options;

var builder = WebApplication.CreateBuilder(args);

builder.AddServiceDefaults();

builder.Services.AddEndpointsApiExplorer();
builder.Services.AddSwaggerGen();

builder.Services.Configure<LlmGatewayOptions>(
    builder.Configuration.GetSection(LlmGatewayOptions.SectionName));

#pragma warning disable EXTEXP0001
builder.Services.AddHttpClient<LlmProxyService>(client =>
{
    client.Timeout = TimeSpan.FromSeconds(120);
})
.RemoveAllResilienceHandlers()
.AddStandardResilienceHandler(options =>
{
    options.Retry.MaxRetryAttempts = 1;
    options.Retry.Delay = TimeSpan.FromMilliseconds(300);
    options.AttemptTimeout.Timeout = TimeSpan.FromSeconds(60);
    options.TotalRequestTimeout.Timeout = TimeSpan.FromSeconds(120);
    options.CircuitBreaker.SamplingDuration = TimeSpan.FromSeconds(120);
});
#pragma warning restore EXTEXP0001

var app = builder.Build();

if (app.Environment.IsDevelopment())
{
    app.UseSwagger();
    app.UseSwaggerUI();
}

app.MapDefaultEndpoints();

app.MapGet("/", (IOptions<LlmGatewayOptions> opts) => Results.Ok(new
{
    service = "LLMGateway",
    status = "running",
    routes = opts.Value.Routes.Keys
}));

app.MapGet("/v1/models", (IOptions<LlmGatewayOptions> opts) =>
{
    var data = opts.Value.Routes.Keys.Select(alias => new
    {
        id = alias,
        @object = "model",
        owned_by = "pickwise-llm-gateway"
    });
    return Results.Ok(new { @object = "list", data });
});

app.MapPost("/v1/chat/completions", async (
    JsonObject payload,
    LlmProxyService proxy,
    CancellationToken ct) =>
{
    return await proxy.ForwardChatCompletionsAsync(payload, ct);
});

app.Run();

