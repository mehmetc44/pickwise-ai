namespace Catalog.Domain.Interfaces;

using Catalog.Domain.Entities;

public interface IProductRepository
{
    Task<Product?> GetByIdAsync(int id, CancellationToken cancellationToken = default);

    Task<(IReadOnlyList<Product> Items, IReadOnlyDictionary<int, string> CategoryNames, long TotalCount)> GetProductsAsync(
        int pageIndex,
        int pageSize,
        string? category = null,
        int? categoryId = null,
        string? searchTerm = null,
        string? sortBy = null,
        CancellationToken cancellationToken = default);
}
