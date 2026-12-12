namespace Catalog.Application.Common.DTOs;

public record SearchProductsRequest(
    string Query,
    int Limit = 20,
    int Offset = 0,
    string? Gender = null,
    string? Category = null,
    int? CategoryId = null,
    string? Color = null,
    string? Size = null,
    decimal? MinPrice = null,
    decimal? MaxPrice = null,
    string SearchMode = "balanced",
    bool UseReranker = true,
    int? RerankTopN = null,
    List<string>? Colors = null
);

