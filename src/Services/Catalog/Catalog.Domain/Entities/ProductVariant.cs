namespace Catalog.Domain.Entities;

public class ProductVariant
{
    private ProductVariant() { } // EF Core

    public string ProductId { get; private set; } = string.Empty;
    public string ModelGroupId { get; private set; } = string.Empty;
    public string? Sku { get; private set; }
    public string? Color { get; private set; }
    public decimal? Price { get; private set; }
    public string? Currency { get; private set; }
    public string? Availability { get; private set; }
    public List<string> Sizes { get; private set; } = [];
    public List<string> Images { get; private set; } = [];
    public string? ProductUrl { get; private set; }
    public DateTime UpdatedAt { get; private set; }

    public ProductModel? Model { get; private set; }
}

