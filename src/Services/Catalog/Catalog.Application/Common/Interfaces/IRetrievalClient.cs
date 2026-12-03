namespace Catalog.Application.Common.Interfaces;

using Catalog.Application.Common.DTOs;

public interface IRetrievalClient
{
    Task<float[]> EmbedAsync(string text, CancellationToken cancellationToken = default);

    Task<IReadOnlyList<RerankScoreDto>> RerankAsync(
        string query,
        IReadOnlyList<string> texts,
        CancellationToken cancellationToken = default);
}

