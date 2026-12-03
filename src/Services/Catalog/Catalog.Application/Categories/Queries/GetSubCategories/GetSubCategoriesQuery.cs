namespace Catalog.Application.Categories.Queries.GetSubCategories;

using Catalog.Application.Common.DTOs;
using Catalog.Domain.Interfaces;
using Mapster;
using MediatR;

public record GetSubCategoriesQuery(int ParentId) : IRequest<List<CategoryDto>>;

public class GetSubCategoriesQueryHandler : IRequestHandler<GetSubCategoriesQuery, List<CategoryDto>>
{
    private readonly ICategoryRepository _categoryRepository;

    public GetSubCategoriesQueryHandler(ICategoryRepository categoryRepository)
    {
        _categoryRepository = categoryRepository;
    }

    public async Task<List<CategoryDto>> Handle(GetSubCategoriesQuery request, CancellationToken cancellationToken)
    {
        var children = await _categoryRepository.GetSubCategoriesAsync(request.ParentId, cancellationToken);
        return children.Adapt<List<CategoryDto>>();
    }
}
