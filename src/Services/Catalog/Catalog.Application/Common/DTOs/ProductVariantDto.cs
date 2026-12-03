namespace Catalog.Application.Common.DTOs;

public record ProductVariantDto(
    string ProductId,
    string ModelGroupId,
    string? Sku,
    string? Color,
    decimal? Price,
    string Currency,
    string? Availability,
    List<string> Sizes,
    List<string> Images,
    string? ProductUrl
);

