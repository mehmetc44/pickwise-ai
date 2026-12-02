namespace Catalog.Application.Common.DTOs;

public record PaginatedResult<T>(
    IReadOnlyList<T> Items,
    int PageIndex,
    int PageSize,
    long TotalCount,
    int TotalPages
);
