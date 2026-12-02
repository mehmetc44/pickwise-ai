namespace Catalog.Application.Common.DTOs;

public record ProductDto(
    int Id,
    string Name,
    string Category,
    decimal Price,
    decimal? OldPrice,
    decimal Rating,
    int Reviews,
    string ImageUrl,
    List<string> Images,
    bool IsNew,
    string? Brand = null,
    string? Color = null,
    string? Gender = null,
    int? CategoryId = null,
    string? ProductUrl = null,
    Dictionary<string, string>? Attributes = null
);
