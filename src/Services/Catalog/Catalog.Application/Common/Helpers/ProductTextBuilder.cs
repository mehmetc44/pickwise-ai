namespace Catalog.Application.Common.Helpers;

using Catalog.Domain.Entities;

public static class ProductTextBuilder
{
    public static string BuildRerankerText(this ProductModel model)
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

