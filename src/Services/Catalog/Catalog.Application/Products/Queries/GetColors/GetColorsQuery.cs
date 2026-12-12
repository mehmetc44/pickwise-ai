namespace Catalog.Application.Products.Queries.GetColors;

using Catalog.Domain.Interfaces;
using MediatR;

public record GetColorsQuery() : IRequest<IReadOnlyList<string>>;

public class GetColorsQueryHandler : IRequestHandler<GetColorsQuery, IReadOnlyList<string>>
{
    private readonly IProductRepository _productRepository;

    public GetColorsQueryHandler(IProductRepository productRepository)
    {
        _productRepository = productRepository;
    }

    public Task<IReadOnlyList<string>> Handle(GetColorsQuery request, CancellationToken cancellationToken)
    {
        return _productRepository.GetDistinctColorsAsync(cancellationToken);
    }
}

