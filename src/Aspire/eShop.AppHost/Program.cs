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
                        .WithEnvironment("OPENROUTER_API_KEY", Environment.GetEnvironmentVariable("OPENROUTER_API_KEY") ?? "");

catalogApi.WithReference(retrievalApi.GetEndpoint("http"));


builder.Build().Run();
