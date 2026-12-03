namespace Catalog.Infrastructure.Services;

using System.Net.Http.Json;
using Catalog.Application.Common.DTOs;
using Catalog.Application.Common.Interfaces;

public class RetrievalHttpClient : IRetrievalClient
{
    private readonly HttpClient _httpClient;

    public RetrievalHttpClient(HttpClient httpClient)
    {
        _httpClient = httpClient;
    }

    public async Task<float[]> EmbedAsync(string text, CancellationToken cancellationToken = default)
    {
        var response = await _httpClient.PostAsJsonAsync(
            "/embed",
            new { inputs = text, normalize = true, truncate = true },
            cancellationToken);

        response.EnsureSuccessStatusCode();

        var vectors = await response.Content.ReadFromJsonAsync<List<float[]>>(cancellationToken: cancellationToken);
        if (vectors is null || vectors.Count == 0)
        {
            throw new InvalidOperationException("Retrieval.API /embed boş yanıt döndürdü.");
        }

        return vectors[0];
    }

    public async Task<IReadOnlyList<RerankScoreDto>> RerankAsync(
        string query,
        IReadOnlyList<string> texts,
        CancellationToken cancellationToken = default)
    {
        if (texts.Count == 0)
        {
            return [];
        }

        var response = await _httpClient.PostAsJsonAsync(
            "/rerank",
            new { query, texts, truncate = true },
            cancellationToken);

        response.EnsureSuccessStatusCode();

        var items = await response.Content.ReadFromJsonAsync<List<RerankScoreDto>>(cancellationToken: cancellationToken);
        return items ?? [];
    }
}

