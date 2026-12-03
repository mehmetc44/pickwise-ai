namespace Catalog.Domain.Entities;

using Catalog.Domain.Primitives;

public class Category : Entity<int>
{
    private Category() { } // EF Core

    public Category(
        int id,
        string name,
        string slug,
        short level,
        string fullPath,
        int? parentId = null,
        bool isLeaf = false) : base(id)
    {
        Name = name;
        Slug = slug;
        ParentId = parentId;
        Level = level;
        FullPath = fullPath;
        IsLeaf = isLeaf;
    }

    public string Name { get; private set; } = string.Empty;
    public string Slug { get; private set; } = string.Empty;
    public int? ParentId { get; private set; }
    public short Level { get; private set; }
    public string FullPath { get; private set; } = string.Empty;
    public bool IsLeaf { get; private set; }
}
