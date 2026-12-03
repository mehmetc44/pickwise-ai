namespace Catalog.Domain.Entities;

public class ProductModel
{
    private ProductModel() { } // EF Core

    public string ModelGroupId { get; private set; } = string.Empty;
    public string? RepresentativeProductId { get; private set; }
    public int? CategoryId { get; private set; }
    public string Name { get; private set; } = string.Empty;
    public string? Brand { get; private set; }
    public string? Gender { get; private set; }
    public string? CategoryPath { get; private set; }
    public string? Description { get; private set; }
    public string? Fabric { get; private set; }
    public Dictionary<string, string> Attributes { get; private set; } = [];
    public string ContentHash { get; private set; } = string.Empty;
    public float[]? Embedding { get; private set; }
    public DateTime CreatedAt { get; private set; }
    public DateTime UpdatedAt { get; private set; }

    public Category? Category { get; private set; }
    public ICollection<ProductVariant> Variants { get; private set; } = [];
}

