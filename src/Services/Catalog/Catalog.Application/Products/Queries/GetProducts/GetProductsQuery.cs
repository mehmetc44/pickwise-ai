namespace Catalog.Application.Products.Queries.GetProducts;

using Catalog.Application.Common.DTOs;
using Catalog.Domain.Interfaces;
using MediatR;

public record GetProductsQuery(
    int PageIndex = 1,
    int PageSize = 20,
    string? Category = null,
    int? CategoryId = null,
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

        var (items, categoryNames, totalCount) = await _productRepository.GetProductsAsync(
            page,
            size,
            request.Category,
            request.CategoryId,
            request.SearchTerm,
            request.SortBy,
            cancellationToken);

        var dtos = items.Select(p =>
        {
            var catName = p.CategoryId.HasValue && categoryNames.TryGetValue(p.CategoryId.Value, out var cName)
                ? cName
                : "Genel";

            var price = p.Price?.Amount ?? 0;
            var imagesList = p.Images.ToList();
            var mainImage = imagesList.FirstOrDefault() 
                ?? "https://images.unsplash.com/photo-1505740420928-5e560c06d30e?q=80&w=600&auto=format&fit=crop";

            return new ProductDto(
                p.Id,
                p.Name,
                catName,
                price,
                price > 0 ? (decimal?)Math.Round(price * 1.15m, 2) : null,
                p.Rating ?? 0,
                p.ReviewCount ?? (p.RatingCount ?? 0),
                mainImage,
                imagesList,
                p.Id > 11000,
                p.Brand,
                p.Color,
                p.Gender,
                p.CategoryId,
                p.ProductUrl,
                p.Attributes
            );
        }).ToList();

        var totalPages = (int)Math.Ceiling((double)totalCount / size);
        return new PaginatedResult<ProductDto>(dtos, page, size, totalCount, totalPages);
    }
}
