namespace Catalog.Application.Products.Queries.GetProducts;

using Catalog.Application.Common.DTOs;
using Catalog.Application.Common.Mappings;
using Catalog.Domain.Interfaces;
using Mapster;
using MediatR;

public record GetProductsQuery(
    int PageIndex = 1,
    int PageSize = 20,
    string? Category = null,
    int? CategoryId = null,
    string? Gender = null,
    string? Color = null,
    string? Size = null,
    decimal? MinPrice = null,
    decimal? MaxPrice = null,
    string? SearchTerm = null,
    string? SortBy = null
) : IRequest<PaginatedResult<ProductDto>>;

public class GetProductsQueryHandler : IRequestHandler<GetProductsQuery, PaginatedResult<ProductDto>>
{
    private readonly IProductRepository _productRepository;

    public GetProductsQueryHandler(IProductRepository productRepository)
    {
        _productRepository = productRepository;
    }

    public async Task<PaginatedResult<ProductDto>> Handle(GetProductsQuery request, CancellationToken cancellationToken)
    {
        var page = Math.Max(1, request.PageIndex);
        var size = request.PageSize is > 0 and <= 100 ? request.PageSize : 20;

        var (items, totalCount) = await _productRepository.GetProductsAsync(
            page,
            size,
            request.Category,
            request.CategoryId,
            request.Gender,
            request.Color,
            request.Size,
            request.MinPrice,
            request.MaxPrice,
            request.SearchTerm,
            request.SortBy,
            cancellationToken);

        var dtos = string.IsNullOrWhiteSpace(request.Color)
            ? items.Adapt<List<ProductDto>>()
            : items.Select(m => m.ToDto(preferredColor: request.Color)).ToList();

        var totalPages = (int)Math.Ceiling((double)totalCount / size);
        return new PaginatedResult<ProductDto>(dtos, page, size, totalCount, totalPages);
    }
}
