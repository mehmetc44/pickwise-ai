namespace Catalog.Application.Common.Helpers;

using Catalog.Application.Common.DTOs;
using Catalog.Domain.Entities;

public static class ProductMapper
{
    private const string FallbackImage = "https://via.placeholder.com/600x800?text=Gorsel+Yok";

    public static ProductDto ToDto(
        ProductModel model,
        string? preferredVariantId = null,
        string? preferredColor = null,
        double? similarity = null,
        double? rrfScore = null,
        double? rerankScore = null)
    {
        var variants = model.Variants.OrderBy(v => v.ProductId).ToList();

        ProductVariant? rep = null;
        if (!string.IsNullOrWhiteSpace(preferredVariantId))
        {
            rep = variants.FirstOrDefault(v => v.ProductId == preferredVariantId);
        }
        if (rep is null && !string.IsNullOrWhiteSpace(preferredColor))
        {
            rep = variants.FirstOrDefault(v =>
                v.Color is not null &&
                v.Color.Contains(preferredColor.Trim(), StringComparison.OrdinalIgnoreCase));
        }
        if (rep is null && !string.IsNullOrWhiteSpace(model.RepresentativeProductId))
        {
            rep = variants.FirstOrDefault(v => v.ProductId == model.RepresentativeProductId);
        }
        rep ??= variants.FirstOrDefault();

        var colors = variants
            .Select(v => v.Color)
            .Where(c => !string.IsNullOrWhiteSpace(c))
            .Distinct()
            .Cast<string>()
            .ToList();

        var images = rep?.Images ?? [];
        var mainImage = images.FirstOrDefault() ?? FallbackImage;

        var categoryName = model.Category?.Name
            ?? model.CategoryPath?.Split('>', StringSplitOptions.TrimEntries).LastOrDefault()
            ?? "Genel";

        var variantDtos = variants.Select(v => new ProductVariantDto(
            v.ProductId,
            v.ModelGroupId,
            v.Sku,
            v.Color,
            v.Price,
            v.Currency ?? "TRY",
            v.Availability,
            v.Sizes,
            v.Images,
            v.ProductUrl
        )).ToList();

        return new ProductDto(
            Id: rep?.ProductId ?? model.RepresentativeProductId ?? model.ModelGroupId,
            ModelGroupId: model.ModelGroupId,
            Name: model.Name,
            Brand: model.Brand,
            Gender: model.Gender,
            CategoryId: model.CategoryId,
            Category: categoryName,
            CategoryPath: model.CategoryPath,
            Description: model.Description,
            Fabric: model.Fabric,
            Attributes: model.Attributes,
            Color: rep?.Color,
            Colors: colors,
            Price: rep?.Price ?? 0m,
            Currency: rep?.Currency ?? "TRY",
            ImageUrl: mainImage,
            Images: images,
            Sizes: rep?.Sizes ?? [],
            ProductUrl: rep?.ProductUrl,
            Variants: variantDtos,
            Similarity: similarity.HasValue ? Math.Round(similarity.Value, 4) : null,
            RrfScore: rrfScore.HasValue ? Math.Round(rrfScore.Value, 6) : null,
            RerankScore: rerankScore.HasValue ? Math.Round(rerankScore.Value, 4) : null
        );
    }

    public static string BuildRerankerText(ProductModel model)
    {
        var colors = string.Join(", ", model.Variants
            .Select(v => v.Color)
            .Where(c => !string.IsNullOrWhiteSpace(c))
            .Distinct());

        var attrs = string.Join(", ", model.Attributes
            .Where(kv => !string.IsNullOrWhiteSpace(kv.Value))
            .Select(kv => $"{kv.Key}: {kv.Value}"));

        var baseText =
            $"{model.Name} | " +
            $"Kategori: {model.CategoryPath ?? ""} | " +
            $"Kumaş: {model.Fabric ?? ""} | " +
            $"Özellikler: {attrs} | " +
            $"Açıklama: {model.Description ?? ""}";

        return string.IsNullOrWhiteSpace(colors) ? baseText : $"{colors} | {baseText}";
    }
}

