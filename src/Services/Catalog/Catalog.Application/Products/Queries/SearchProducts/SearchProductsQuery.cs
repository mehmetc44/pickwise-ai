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

public class SearchProductsQueryHandler : IRequestHandler<SearchProductsQuery, List<ProductDto>>
{
    private const int RrfK = 20;
    private const int DefaultRerankTopN = 25;

    private readonly IProductRepository _productRepository;
    private readonly IRetrievalClient _retrievalClient;

    public SearchProductsQueryHandler(
        IProductRepository productRepository,
        IRetrievalClient retrievalClient)
    {
        _productRepository = productRepository;
        _retrievalClient = retrievalClient;
    }

    public async Task<List<ProductDto>> Handle(SearchProductsQuery request, CancellationToken cancellationToken)
    {
        if (string.IsNullOrWhiteSpace(request.Query))
        {
            return [];
        }

        var limit = Math.Clamp(request.Limit, 1, 100);
        var offset = Math.Max(0, request.Offset);
        var rerankTopN = Math.Clamp(request.RerankTopN ?? DefaultRerankTopN, 1, 100);
        var totalNeeded = offset + limit;
        var stage1Pool = Math.Max(rerankTopN * 2, Math.Max(totalNeeded * 2, 100));

        // Stage 1: Query embedding + Hard SQL filters + pgvector cosine search
        var queryVector = await _retrievalClient.EmbedAsync(request.Query, cancellationToken);
        var (allowedIds, vectorRanked) = await _productRepository.SearchVectorCandidatesAsync(
            queryVector,
            stage1Pool,
            request.Gender,
            request.Category,
            request.CategoryId,
            request.Color,
            request.Size,
            request.MinPrice,
            request.MaxPrice,
            colors: request.Colors,
            cancellationToken);

        if (allowedIds.Count == 0)
        {
            return [];
        }

        // Stage 2: Turkish FTS / Keyword candidates + Weighted RRF (k = 20)
        var keywordRanked = await _productRepository.SearchKeywordCandidatesAsync(
            request.Query,
            allowedIds,
            stage1Pool,
            cancellationToken);

        var (wVec, wKw) = request.SearchMode.ToLowerInvariant() switch
        {
            "exact" => (0.35, 0.65),
            "semantic" => (0.80, 0.20),
            _ => (0.50, 0.50)
        };

        var rrfScores = new Dictionary<string, double>();
        var simMap = new Dictionary<string, double>();

        for (var i = 0; i < vectorRanked.Count; i++)
        {
            var (mgid, sim) = vectorRanked[i];
            simMap[mgid] = sim;
            rrfScores[mgid] = rrfScores.GetValueOrDefault(mgid) + (wVec / (RrfK + i + 1));
        }

        for (var i = 0; i < keywordRanked.Count; i++)
        {
            var mgid = keywordRanked[i];
            rrfScores[mgid] = rrfScores.GetValueOrDefault(mgid) + (wKw / (RrfK + i + 1));
        }

        var topRrfIds = rrfScores
            .OrderByDescending(kv => kv.Value)
            .Take(Math.Max(rerankTopN, totalNeeded))
            .Select(kv => kv.Key)
            .ToList();

        if (topRrfIds.Count == 0)
        {
            return [];
        }

        var modelsMap = await _productRepository.GetModelsByIdsAsync(topRrfIds, cancellationToken);
        var validIds = topRrfIds.Where(modelsMap.ContainsKey).ToList();
        if (validIds.Count == 0 || offset >= validIds.Count)
        {
            return [];
        }

        // Stage 3: Cross-Encoder Reranking on Top-N RRF candidates when offset == 0; fast RRF tail for subsequent pages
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
                    rrfScore: rrfScores[mgid],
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
                    rrfScore: rrfScores[mgid]));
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
                    rrfScore: rrfScores[mgid]);
            })
            .ToList();
    }
}

