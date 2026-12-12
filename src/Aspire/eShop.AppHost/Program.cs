using DotNetEnv;

// .env, csproj tarafından çıktı klasörüne kopyalanır (aspire run'ın çalışma dizininden bağımsız)
Env.Load(Path.Combine(AppContext.BaseDirectory, ".env"));

var builder = DistributedApplication.CreateBuilder(args);

var catalogDb = builder.AddConnectionString("catalog-db");

var catalogApi = builder.AddProject("catalog-api", "../../Services/Catalog/Catalog.API/Catalog.API.csproj")
                        .WithReference(catalogDb);

var apiGateway = builder.AddProject("api-gateway", "../../Gateways/ApiGateway/ApiGateway.csproj");
apiGateway.WithReference(catalogApi);
apiGateway.WithHttpEndpoint(targetPort: 8080) // Gateway'in dinleyeceği port
          .WithExternalHttpEndpoints();

// Angular uygulamasını (npm run start) Aspire içine bir executable olarak ekliyoruz
var webApp = builder.AddExecutable("webapp", "npm", "../../Clients/WebApp", "run", "start")
                    .WithReference(apiGateway)
                    .WithHttpEndpoint(targetPort: 4200) // Sadece targetPort veriyoruz, Aspire kendi proxy portunu rastgele atayacak
                    .WithExternalHttpEndpoints();

// Python AI Retrieval Servisi (/embed + /rerank — uv ile çalıştırılır)
var retrievalDir = Path.GetFullPath(Path.Combine(builder.AppHostDirectory, "../../Services/AI/Retrieval.API"));

var retrievalApi = builder.AddExecutable(
        "retrieval-api",
        "uv",
        retrievalDir,
        "run", "--offline", "--directory", retrievalDir, "python", "-m", "uvicorn", "app.main:app", "--port", "8000"
    )
    .WithHttpEndpoint(targetPort: 8000, name: "http")
    .WithExternalHttpEndpoints();

var llmGateway = builder.AddProject("llm-gateway", "../../Gateways/LLMGateway/LLMGateway.csproj")
                        .WithEnvironment("OPENROUTER_API_KEY", Environment.GetEnvironmentVariable("OPENROUTER_API_KEY") ?? "")
                        .WithEnvironment("DEEPSEEK_API_KEY", Environment.GetEnvironmentVariable("DEEPSEEK_API_KEY") ?? "")
                        .WithEnvironment("NVIDIA_API_KEY", Environment.GetEnvironmentVariable("NVIDIA_API_KEY") ?? "");

// Python AI Assistant Service (LangGraph Supervisor + SearchAgent — run via uv)
var assistantDir = Path.GetFullPath(Path.Combine(builder.AppHostDirectory, "../../Services/AI/Assistant.API"));
var langchainTracing = Environment.GetEnvironmentVariable("LANGCHAIN_TRACING_V2") ?? "false";
var langchainApiKey = Environment.GetEnvironmentVariable("LANGCHAIN_API_KEY") ?? "";
var langchainEndpoint = Environment.GetEnvironmentVariable("LANGCHAIN_ENDPOINT") ?? "https://api.smith.langchain.com";
var langchainProject = Environment.GetEnvironmentVariable("LANGCHAIN_PROJECT") ?? "pickwise-assistant";

var assistantApi = builder.AddExecutable(
        "assistant-api",
        "uv",
        assistantDir,
        "run", "--offline", "--directory", assistantDir, "python", "-m", "uvicorn", "app.main:app", "--port", "8010"
    )
    .WithHttpEndpoint(targetPort: 8010, name: "http")
    .WithExternalHttpEndpoints()
    .WithEnvironment("ASSISTANT_CATALOG_API_URL", catalogApi.GetEndpoint("http"))
    .WithEnvironment("ASSISTANT_LLM_GATEWAY_URL", ReferenceExpression.Create($"{llmGateway.GetEndpoint("http")}/v1"))
    .WithEnvironment("LANGCHAIN_TRACING_V2", langchainTracing)
    .WithEnvironment("LANGCHAIN_API_KEY", langchainApiKey)
    .WithEnvironment("LANGCHAIN_ENDPOINT", langchainEndpoint)
    .WithEnvironment("LANGCHAIN_PROJECT", langchainProject);

var langgraphStudio = builder.AddExecutable(
        "langgraph-studio",
        "uv",
        assistantDir,
        "run", "--offline", "--directory", assistantDir, "langgraph", "dev", "--port", "2024", "--no-browser"
    )
    .WithHttpEndpoint(targetPort: 2024, name: "http")
    .WithExternalHttpEndpoints()
    .WithEnvironment("ASSISTANT_CATALOG_API_URL", catalogApi.GetEndpoint("http"))
    .WithEnvironment("ASSISTANT_LLM_GATEWAY_URL", ReferenceExpression.Create($"{llmGateway.GetEndpoint("http")}/v1"))
    .WithEnvironment("LANGCHAIN_TRACING_V2", langchainTracing)
    .WithEnvironment("LANGCHAIN_API_KEY", langchainApiKey)
    .WithEnvironment("LANGCHAIN_ENDPOINT", langchainEndpoint)
    .WithEnvironment("LANGCHAIN_PROJECT", langchainProject);

catalogApi.WithReference(retrievalApi.GetEndpoint("http"));


builder.Build().Run();
