namespace Catalog.Application.Products.Queries.SearchProducts;

using Catalog.Application.Common.DTOs;
using Catalog.Application.Common.Helpers;
using Catalog.Application.Common.Interfaces;
using Catalog.Application.Common.Mappings;
using Catalog.Domain.Interfaces;
using MediatR;

public record SearchProductsQuery(
    string Query,
    int Limit = 20,
    int Offset = 0,
    string? Gender = null,
    string? Category = null,
    int? CategoryId = null,
    string? Color = null,
    string? Size = null,
    decimal? MinPrice = null,
    decimal? MaxPrice = null,
    string SearchMode = "balanced",
    bool UseReranker = true,
    int? RerankTopN = null,
    List<string>? Colors = null
) : IRequest<List<ProductDto>>;

public sealed class VectorWeightConfig
{
    public double Balanced { get; init; }
    public double Exact { get; init; }
    public double Semantic { get; init; }
}

public sealed class SearchConfig
{
    public int DefaultRerankTopN { get; init; }
    public int MinCandidatesPerEngine { get; init; }
    public VectorWeightConfig VectorWeight { get; init; } = null!;
}

public class SearchProductsQueryHandler : IRequestHandler<SearchProductsQuery, List<ProductDto>>
{
    private readonly IProductRepository _productRepository;
    private readonly IRetrievalClient _retrievalClient;
    private readonly SearchConfig _searchConfig;

    public SearchProductsQueryHandler(
        IProductRepository productRepository,
        IRetrievalClient retrievalClient,
        SearchConfig searchConfig)
    {
        _productRepository = productRepository;
        _retrievalClient = retrievalClient;
        _searchConfig = searchConfig;
    }

    public async Task<List<ProductDto>> Handle(SearchProductsQuery request, CancellationToken cancellationToken)
    {
        if (string.IsNullOrWhiteSpace(request.Query))
        {
            return [];
        }

        var limit = Math.Clamp(request.Limit, 1, 100);
        var offset = Math.Max(0, request.Offset);
        var defaultRerankTopN = Math.Clamp(_searchConfig.DefaultRerankTopN, 1, 100);
        var rerankTopN = Math.Clamp(request.RerankTopN ?? defaultRerankTopN, 1, 100);
        var minCandidates = Math.Max(1, _searchConfig.MinCandidatesPerEngine);
        var totalNeeded = offset + limit;
        var candidatePool = Math.Max(rerankTopN * 2, Math.Max(totalNeeded * 2, minCandidates));

        // Query embedding + Hard SQL filters + pgvector cosine search (LIMIT candidatePool)
        var queryVector = await _retrievalClient.EmbedAsync(request.Query, cancellationToken);
        var vectorRanked = await _productRepository.SearchVectorCandidatesAsync(
            queryVector,
            candidatePool,
            request.Gender,
            request.Category,
            request.CategoryId,
            request.Color,
            request.Size,
            request.MinPrice,
            request.MaxPrice,
            colors: request.Colors,
            cancellationToken);

        // Indexed Turkish FTS (search_tsv + GIN) with direct SQL filters + Min-Max RSF
        // Run sequentially because both methods share the scoped DbContext NpgsqlConnection.
        var keywordRanked = await _productRepository.SearchKeywordCandidatesAsync(
            request.Query,
            candidatePool,
            request.Gender,
            request.Category,
            request.CategoryId,
            request.Color,
            request.Size,
            request.MinPrice,
            request.MaxPrice,
            colors: request.Colors,
            cancellationToken);

        if (vectorRanked.Count == 0 && keywordRanked.Count == 0)
        {
            return [];
        }

        var alpha = Math.Clamp(
            request.SearchMode.ToLowerInvariant() switch
            {
                "exact" => _searchConfig.VectorWeight.Exact,
                "semantic" => _searchConfig.VectorWeight.Semantic,
                _ => _searchConfig.VectorWeight.Balanced
            },
            0.0,
            1.0);
        var wKw = 1.0 - alpha;

        var simMap = new Dictionary<string, double>(vectorRanked.Count);
        foreach (var (mgid, sim) in vectorRanked)
        {
            simMap[mgid] = sim;
        }

        var vecNorm = NormalizeMinMax(vectorRanked);
        var kwNorm = NormalizeMinMax(keywordRanked);

        var candidateIds = new HashSet<string>(vecNorm.Keys, StringComparer.Ordinal);
        candidateIds.UnionWith(kwNorm.Keys);

        var fusionScores = new Dictionary<string, double>(candidateIds.Count, StringComparer.Ordinal);
        foreach (var mgid in candidateIds)
        {
            var v = vecNorm.GetValueOrDefault(mgid, 0.0);
            var k = kwNorm.GetValueOrDefault(mgid, 0.0);
            fusionScores[mgid] = alpha * v + wKw * k;
        }

        var topFusionIds = fusionScores
            .OrderByDescending(kv => kv.Value)
            .ThenBy(kv => kv.Key, StringComparer.Ordinal)
            .Take(Math.Max(rerankTopN, totalNeeded))
            .Select(kv => kv.Key)
            .ToList();

        if (topFusionIds.Count == 0)
        {
            return [];
        }

        var modelsMap = await _productRepository.GetModelsByIdsAsync(topFusionIds, cancellationToken);
        var validIds = topFusionIds.Where(modelsMap.ContainsKey).ToList();
        if (validIds.Count == 0 || offset >= validIds.Count)
        {
            return [];
        }

        // Stage 3: Cross-Encoder Reranking on Top-N RSF candidates when offset == 0; fast RSF tail for subsequent pages
        if (request.UseReranker && offset == 0)
        {
            var rerankIds = validIds.Take(rerankTopN).ToList();
            var tailIds = validIds.Skip(rerankTopN).ToList();

            var docs = rerankIds.Select(id => modelsMap[id].BuildRerankerText()).ToList();
            var reranked = await _retrievalClient.RerankAsync(request.Query, docs, cancellationToken);

            var results = new List<ProductDto>(Math.Min(limit, validIds.Count));
            foreach (var item in reranked)
            {
                if (item.Index < 0 || item.Index >= rerankIds.Count)
                {
                    continue;
                }

                var mgid = rerankIds[item.Index];
                double? sim = simMap.TryGetValue(mgid, out var s) ? s : null;
                results.Add(modelsMap[mgid].ToDto(
                    preferredColor: request.Color,
                    preferredColors: request.Colors,
                    similarity: sim,
                    rrfScore: fusionScores[mgid],
                    rerankScore: item.Score));
            }

            foreach (var mgid in tailIds)
            {
                if (results.Count >= limit)
                {
                    break;
                }
                double? sim = simMap.TryGetValue(mgid, out var s) ? s : null;
                results.Add(modelsMap[mgid].ToDto(
                    preferredColor: request.Color,
                    preferredColors: request.Colors,
                    similarity: sim,
                    rrfScore: fusionScores[mgid]));
            }

            return results.Take(limit).ToList();
        }

        return validIds
            .Skip(offset)
            .Take(limit)
            .Select(mgid =>
            {
                double? sim = simMap.TryGetValue(mgid, out var s) ? s : null;
                return modelsMap[mgid].ToDto(
                    preferredColor: request.Color,
                    preferredColors: request.Colors,
                    similarity: sim,
                    rrfScore: fusionScores[mgid]);
            })
            .ToList();
    }

    private static Dictionary<string, double> NormalizeMinMax(
        IReadOnlyList<(string ModelGroupId, double Score)> items)
    {
        var result = new Dictionary<string, double>(items.Count, StringComparer.Ordinal);
        if (items.Count == 0)
        {
            return result;
        }

        var min = double.PositiveInfinity;
        var max = double.NegativeInfinity;
        for (var i = 0; i < items.Count; i++)
        {
            var score = items[i].Score;
            if (score < min) min = score;
            if (score > max) max = score;
        }

        var span = max - min;
        for (var i = 0; i < items.Count; i++)
        {
            var (mgid, score) = items[i];
            // Single/equal-score guard: avoid inflating a lone weak OR match to 1.0
            var norm = span <= 1e-12
                ? Math.Clamp(score, 0.0, 1.0)
                : (score - min) / span;

            if (!result.TryGetValue(mgid, out var existing) || norm > existing)
            {
                result[mgid] = norm;
            }
        }

        return result;
    }
}

