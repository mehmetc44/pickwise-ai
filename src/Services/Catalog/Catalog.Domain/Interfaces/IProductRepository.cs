namespace Catalog.Domain.Interfaces;

using Catalog.Domain.Entities;

public interface IProductRepository
{
    Task<ProductModel?> GetByIdAsync(string id, CancellationToken cancellationToken = default);

    Task<(IReadOnlyList<ProductModel> Items, long TotalCount)> GetProductsAsync(
        int pageIndex,
        int pageSize,
        string? category = null,
        int? categoryId = null,
        string? gender = null,
        string? color = null,
        string? size = null,
        decimal? minPrice = null,
        decimal? maxPrice = null,
        string? searchTerm = null,
        string? sortBy = null,
        CancellationToken cancellationToken = default);

    Task<IReadOnlyList<(string ModelGroupId, double Similarity)>> SearchVectorCandidatesAsync(
        float[] queryVector,
        int topK,
        string? gender = null,
        string? category = null,
        int? categoryId = null,
        string? color = null,
        string? size = null,
        decimal? minPrice = null,
        decimal? maxPrice = null,
        IReadOnlyList<string>? colors = null,
        CancellationToken cancellationToken = default);

    Task<IReadOnlyList<string>> GetDistinctColorsAsync(CancellationToken cancellationToken = default);

    Task<IReadOnlyList<(string ModelGroupId, double RankScore)>> SearchKeywordCandidatesAsync(
        string query,
        int topK,
        string? gender = null,
        string? category = null,
        int? categoryId = null,
        string? color = null,
        string? size = null,
        decimal? minPrice = null,
        decimal? maxPrice = null,
        IReadOnlyList<string>? colors = null,
        CancellationToken cancellationToken = default);

    Task<IReadOnlyDictionary<string, ProductModel>> GetModelsByIdsAsync(
        IReadOnlyList<string> modelGroupIds,
        CancellationToken cancellationToken = default);
}
