namespace Catalog.Application.Products.Queries.SearchProducts;

using Catalog.Application.Common.DTOs;
using Catalog.Application.Common.Helpers;
using Catalog.Application.Common.Interfaces;
using Catalog.Domain.Interfaces;
using MediatR;

public record SearchProductsQuery(
    string Query,
    int Limit = 20,
    string? Gender = null,
    string? Category = null,
    int? CategoryId = null,
    string? Color = null,
    string? Size = null,
    decimal? MinPrice = null,
    decimal? MaxPrice = null,
    string SearchMode = "balanced",
    bool UseReranker = true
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
        var stage1Pool = Math.Max(DefaultRerankTopN * 2, Math.Max(limit * 3, 50));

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

        var rerankPoolSize = Math.Max(DefaultRerankTopN, limit);
        var candidateIds = rrfScores
            .OrderByDescending(kv => kv.Value)
            .Take(rerankPoolSize)
            .Select(kv => kv.Key)
            .ToList();

        if (candidateIds.Count == 0)
        {
            return [];
        }

        var modelsMap = await _productRepository.GetModelsByIdsAsync(candidateIds, cancellationToken);
        var validIds = candidateIds.Where(modelsMap.ContainsKey).ToList();
        if (validIds.Count == 0)
        {
            return [];
        }

        // Stage 3: Cross-Encoder Reranking (Retrieval.API /rerank)
        if (request.UseReranker)
        {
            var docs = validIds.Select(id => ProductMapper.BuildRerankerText(modelsMap[id])).ToList();
            var reranked = await _retrievalClient.RerankAsync(request.Query, docs, cancellationToken);

            var results = new List<ProductDto>(Math.Min(limit, reranked.Count));
            foreach (var item in reranked.Take(limit))
            {
                if (item.Index < 0 || item.Index >= validIds.Count)
                {
                    continue;
                }

                var mgid = validIds[item.Index];
                var model = modelsMap[mgid];
                double? sim = simMap.TryGetValue(mgid, out var s) ? s : null;
                results.Add(ProductMapper.ToDto(
                    model,
                    preferredColor: request.Color,
                    similarity: sim,
                    rrfScore: rrfScores[mgid],
                    rerankScore: item.Score));
            }
            return results;
        }

        return validIds
            .Take(limit)
            .Select(mgid =>
            {
                double? sim = simMap.TryGetValue(mgid, out var s) ? s : null;
                return ProductMapper.ToDto(
                    modelsMap[mgid],
                    preferredColor: request.Color,
                    similarity: sim,
                    rrfScore: rrfScores[mgid]);
            })
            .ToList();
    }
}

