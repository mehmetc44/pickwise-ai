namespace Catalog.Application.Products.Queries.GetProductById;

using Catalog.Application.Common.DTOs;
using Catalog.Application.Common.Mappings;
using Catalog.Domain.Interfaces;
using MediatR;

public record GetProductByIdQuery(string Id) : IRequest<ProductDto?>;

public class GetProductByIdQueryHandler : IRequestHandler<GetProductByIdQuery, ProductDto?>
{
    private readonly IProductRepository _productRepository;

    public GetProductByIdQueryHandler(IProductRepository productRepository)
    {
        _productRepository = productRepository;
    }

    public async Task<ProductDto?> Handle(GetProductByIdQuery request, CancellationToken cancellationToken)
    {
        var model = await _productRepository.GetByIdAsync(request.Id, cancellationToken);
        return model?.ToDto(preferredVariantId: request.Id);
    }
}
