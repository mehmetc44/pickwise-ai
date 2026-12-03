namespace Catalog.Application.Categories.Queries.GetCategoryById;

using Catalog.Application.Common.DTOs;
using Catalog.Domain.Interfaces;
using Mapster;
using MediatR;

public record GetCategoryByIdQuery(int Id) : IRequest<CategoryDto?>;

public class GetCategoryByIdQueryHandler : IRequestHandler<GetCategoryByIdQuery, CategoryDto?>
{
    private readonly ICategoryRepository _categoryRepository;

    public GetCategoryByIdQueryHandler(ICategoryRepository categoryRepository)
    {
        _categoryRepository = categoryRepository;
    }

    public async Task<CategoryDto?> Handle(GetCategoryByIdQuery request, CancellationToken cancellationToken)
    {
        var category = await _categoryRepository.GetByIdAsync(request.Id, cancellationToken);
        if (category is null)
        {
            return null;
        }

        var subCategories = await _categoryRepository.GetSubCategoriesAsync(category.Id, cancellationToken);
        return category.Adapt<CategoryDto>() with
        {
            SubCategories = subCategories.Adapt<List<CategoryDto>>()
        };
    }
}
