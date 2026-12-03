namespace Catalog.Application.Common.DTOs;

public record ProductDto(
    string Id,
    string ModelGroupId,
    string Name,
    string? Brand,
    string? Gender,
    int? CategoryId,
    string Category,
    string? CategoryPath,
    string? Description,
    string? Fabric,
    Dictionary<string, string> Attributes,
    string? Color,
    List<string> Colors,
    decimal Price,
    string Currency,
    string ImageUrl,
    List<string> Images,
    List<string> Sizes,
    string? ProductUrl,
    List<ProductVariantDto> Variants,
    double? Similarity = null,
    double? RrfScore = null,
    double? RerankScore = null
);
