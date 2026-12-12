namespace Catalog.Application.Common.Mappings;

using Catalog.Application.Common.DTOs;
using Catalog.Domain.Entities;
using Mapster;

public class CatalogMappingConfig : IRegister
{
    private const string FallbackImage = "https://via.placeholder.com/600x800?text=Gorsel+Yok";

    public void Register(TypeAdapterConfig config)
    {
        config.NewConfig<Category, CategoryDto>()
            .Map(dest => dest.SubCategories, src => (List<CategoryDto>?)null);

        config.NewConfig<ProductVariant, ProductVariantDto>()
            .Map(dest => dest.Currency, src => src.Currency ?? "TRY");

        config.NewConfig<ProductModel, ProductDto>()
            .MapWith(src => MapProductModel(src));
    }

    private static ProductDto MapProductModel(ProductModel src)
    {
        var parameters = MapContext.Current?.Parameters;
        var preferredVariantId = parameters != null && parameters.TryGetValue("preferredVariantId", out var pvid)
            ? pvid as string
            : null;
        var preferredColor = parameters != null && parameters.TryGetValue("preferredColor", out var pcol)
            ? pcol as string
            : null;
        var preferredColors = parameters != null && parameters.TryGetValue("preferredColors", out var pcols)
            ? pcols as IReadOnlyList<string>
            : null;
        var similarity = parameters != null && parameters.TryGetValue("similarity", out var psim)
            ? psim as double?
            : null;
        var rrfScore = parameters != null && parameters.TryGetValue("rrfScore", out var prrf)
            ? prrf as double?
            : null;
        var rerankScore = parameters != null && parameters.TryGetValue("rerankScore", out var prrk)
            ? prrk as double?
            : null;

        var variants = src.Variants.OrderBy(v => v.ProductId).ToList();
        var rep = ResolveRepresentativeVariant(src, variants, preferredVariantId, preferredColor, preferredColors);

        var colors = variants
            .Select(v => v.Color)
            .Where(c => !string.IsNullOrWhiteSpace(c))
            .Distinct()
            .Cast<string>()
            .ToList();

        var images = rep?.Images ?? [];
        var mainImage = images.FirstOrDefault() ?? FallbackImage;

        var categoryName = src.Category?.Name
            ?? src.CategoryPath?.Split('>', StringSplitOptions.TrimEntries).LastOrDefault()
            ?? "Genel";

        return new ProductDto(
            Id: rep?.ProductId ?? src.RepresentativeProductId ?? src.ModelGroupId,
            ModelGroupId: src.ModelGroupId,
            Name: src.Name,
            Brand: src.Brand,
            Gender: src.Gender,
            CategoryId: src.CategoryId,
            Category: categoryName,
            CategoryPath: src.CategoryPath,
            Description: src.Description,
            Fabric: src.Fabric,
            Attributes: src.Attributes,
            Color: rep?.Color,
            Colors: colors,
            Price: rep?.Price ?? 0m,
            Currency: rep?.Currency ?? "TRY",
            ImageUrl: mainImage,
            Images: images,
            Sizes: rep?.Sizes ?? [],
            ProductUrl: rep?.ProductUrl,
            Variants: variants.Adapt<List<ProductVariantDto>>(),
            Similarity: similarity.HasValue ? Math.Round(similarity.Value, 4) : null,
            RrfScore: rrfScore.HasValue ? Math.Round(rrfScore.Value, 6) : null,
            RerankScore: rerankScore.HasValue ? Math.Round(rerankScore.Value, 4) : null
        );
    }

    private static ProductVariant? ResolveRepresentativeVariant(
        ProductModel src,
        IReadOnlyList<ProductVariant> variants,
        string? preferredVariantId,
        string? preferredColor,
        IReadOnlyList<string>? preferredColors)
    {
        if (!string.IsNullOrWhiteSpace(preferredVariantId))
        {
            var byId = variants.FirstOrDefault(v => v.ProductId == preferredVariantId);
            if (byId is not null) return byId;
        }

        var colorCandidates = new List<string>();
        if (!string.IsNullOrWhiteSpace(preferredColor))
        {
            colorCandidates.Add(preferredColor.Trim());
        }
        if (preferredColors is not null)
        {
            foreach (var c in preferredColors)
            {
                if (!string.IsNullOrWhiteSpace(c))
                {
                    colorCandidates.Add(c.Trim());
                }
            }
        }

        foreach (var candidate in colorCandidates)
        {
            var byColor = variants.FirstOrDefault(v =>
                v.Color is not null &&
                v.Color.Contains(candidate, StringComparison.OrdinalIgnoreCase));
            if (byColor is not null) return byColor;
        }

        if (!string.IsNullOrWhiteSpace(src.RepresentativeProductId))
        {
            var byRep = variants.FirstOrDefault(v => v.ProductId == src.RepresentativeProductId);
            if (byRep is not null) return byRep;
        }

        return variants.FirstOrDefault();
    }
}

public static class ProductMappingExtensions
{
    public static ProductDto ToDto(
        this ProductModel model,
        string? preferredVariantId = null,
        string? preferredColor = null,
        IReadOnlyList<string>? preferredColors = null,
        double? similarity = null,
        double? rrfScore = null,
        double? rerankScore = null)
    {
        return model.BuildAdapter()
            .AddParameters("preferredVariantId", preferredVariantId!)
            .AddParameters("preferredColor", preferredColor!)
            .AddParameters("preferredColors", preferredColors!)
            .AddParameters("similarity", similarity!)
            .AddParameters("rrfScore", rrfScore!)
            .AddParameters("rerankScore", rerankScore!)
            .AdaptToType<ProductDto>();
    }
}

