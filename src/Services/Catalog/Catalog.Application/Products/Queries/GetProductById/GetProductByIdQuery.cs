namespace Catalog.Application.Products.Queries.GetProductById;

using Catalog.Application.Common.DTOs;
using Catalog.Domain.Interfaces;
using MediatR;

public record GetProductByIdQuery(int Id) : IRequest<ProductDto?>;

public class GetProductByIdQueryHandler : IRequestHandler<GetProductByIdQuery, ProductDto?>
{
    private readonly IProductRepository _productRepository;
    private readonly ICategoryRepository _categoryRepository;

    public GetProductByIdQueryHandler(
        IProductRepository productRepository, 
        ICategoryRepository categoryRepository)
    {
        _productRepository = productRepository;
        _categoryRepository = categoryRepository;
    }

    public async Task<ProductDto?> Handle(GetProductByIdQuery request, CancellationToken cancellationToken)
    {
        var product = await _productRepository.GetByIdAsync(request.Id, cancellationToken);
        if (product == null)
        {
            return null;
        }

        string categoryName = "Genel";
        if (product.CategoryId.HasValue)
        {
            var cat = await _categoryRepository.GetByIdAsync(product.CategoryId.Value, cancellationToken);
            if (cat != null)
            {
                categoryName = cat.Name;
            }
        }

        var price = product.Price?.Amount ?? 0;
        var imagesList = product.Images.ToList();
        var mainImage = imagesList.FirstOrDefault() 
            ?? "https://images.unsplash.com/photo-1505740420928-5e560c06d30e?q=80&w=600&auto=format&fit=crop";

        return new ProductDto(
            product.Id,
            product.Name,
            categoryName,
            price,
            price > 0 ? (decimal?)Math.Round(price * 1.15m, 2) : null,
            product.Rating ?? 0,
            product.ReviewCount ?? (product.RatingCount ?? 0),
            mainImage,
            imagesList,
            product.Id > 11000,
            product.Brand,
            product.Color,
            product.Gender,
            product.CategoryId,
            product.ProductUrl,
            product.Attributes
        );
    }
}
