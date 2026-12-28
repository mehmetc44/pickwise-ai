using Catalog.API.Endpoints;
using Catalog.Application;
using Catalog.Application.Common.Interfaces;
using Catalog.Application.Products.Queries.SearchProducts;
using Catalog.Infrastructure;
using Catalog.Infrastructure.Data;
using Catalog.Infrastructure.Services;
using DotNetEnv;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Http.Resilience;

// Standalone fallback: load centralized AppHost .env only when Aspire has not injected the DB connection string
if (string.IsNullOrEmpty(Environment.GetEnvironmentVariable("ConnectionStrings__catalog-db")))
{
    var cwdAppHostEnv = Path.GetFullPath(Path.Combine(Directory.GetCurrentDirectory(), "..", "..", "Aspire", "eShop.AppHost", ".env"));
    var binAppHostEnv = Path.GetFullPath(Path.Combine(AppContext.BaseDirectory, "..", "..", "..", "..", "..", "Aspire", "eShop.AppHost", ".env"));
    if (File.Exists(cwdAppHostEnv))
    {
        Env.Load(cwdAppHostEnv);
    }
    else if (File.Exists(binAppHostEnv))
    {
        Env.Load(binAppHostEnv);
    }
}

var builder = WebApplication.CreateBuilder(args);

// ServiceDefaults: OpenTelemetry, HealthChecks, ServiceDiscovery
builder.AddServiceDefaults();

// Add DbContext via Aspire with vector support
builder.AddNpgsqlDbContext<CatalogDbContext>("catalog-db", configureDbContextOptions: options =>
{
    options.UseNpgsql(npgsqlOptions =>
    {
        npgsqlOptions.UseVector();
    });
});

// Clean Architecture: Application & Infrastructure layers
builder.Services.AddApplicationServices();
builder.Services.AddInfrastructureServices();
builder.Services.AddScoped(sp =>
{
    var cfg = sp.GetRequiredService<IConfiguration>().GetSection("Search").Get<SearchConfig>();
    if (cfg is null || cfg.VectorWeight is null || cfg.DefaultRerankTopN <= 0 || cfg.MinCandidatesPerEngine <= 0)
    {
        throw new InvalidOperationException("Missing or invalid 'Search' configuration section in appsettings.json.");
    }
    return cfg;
});

// AI Retrieval service (via Aspire Service Discovery: retrieval-api)
#pragma warning disable EXTEXP0001
builder.Services.AddHttpClient<IRetrievalClient, RetrievalHttpClient>(client =>
{
    client.BaseAddress = new Uri("http+https://retrieval-api");
    client.Timeout = TimeSpan.FromSeconds(120);
})
.RemoveAllResilienceHandlers()
.AddStandardResilienceHandler(options =>
{
    options.AttemptTimeout.Timeout = TimeSpan.FromSeconds(60);
    options.TotalRequestTimeout.Timeout = TimeSpan.FromSeconds(120);
    options.CircuitBreaker.SamplingDuration = TimeSpan.FromSeconds(120);
});
#pragma warning restore EXTEXP0001

// CORS policy (for UI and API Gateway access)
builder.Services.AddCors(options =>
{
    options.AddDefaultPolicy(policy =>
    {
        policy.AllowAnyOrigin()
              .AllowAnyMethod()
              .AllowAnyHeader();
    });
});

builder.Services.AddEndpointsApiExplorer();
builder.Services.AddSwaggerGen();

var app = builder.Build();

var startupSearchConfig = app.Configuration.GetSection("Search").Get<SearchConfig>();
if (startupSearchConfig is null || startupSearchConfig.VectorWeight is null || startupSearchConfig.DefaultRerankTopN <= 0 || startupSearchConfig.MinCandidatesPerEngine <= 0)
{
    throw new InvalidOperationException("Missing or invalid 'Search' configuration section in appsettings.json.");
}

if (app.Environment.IsDevelopment())
{
    app.UseSwagger();
    app.UseSwaggerUI();
}

app.UseCors();

// Health check endpoints: /health and /alive
app.MapDefaultEndpoints();

// Root endpoint
app.MapGet("/", () => Results.Ok(new { service = "Catalog API", status = "running", version = "1.0.0" }));

// Category Minimal API endpoints
app.MapCategoryEndpoints();

// Product Minimal API endpoints
app.MapProductEndpoints();

// Ensure idempotent search_tsv generated column and GIN/HNSW/B-Tree indexes exist
using (var scope = app.Services.CreateScope())
{
    var db = scope.ServiceProvider.GetRequiredService<CatalogDbContext>();
    var startupLogger = scope.ServiceProvider.GetRequiredService<ILogger<Program>>();
    await SearchIndexInitializer.EnsureSearchIndexesAsync(db, startupLogger);
}

app.Run();
