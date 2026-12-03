namespace Catalog.Application.Categories.Queries.GetCategories;

using Catalog.Application.Common.DTOs;
using Catalog.Domain.Interfaces;
using Mapster;
using MediatR;

public record GetCategoriesQuery(bool IncludeSubCategories = true) : IRequest<List<CategoryDto>>;

public class GetCategoriesQueryHandler : IRequestHandler<GetCategoriesQuery, List<CategoryDto>>
{
    private readonly ICategoryRepository _categoryRepository;

    public GetCategoriesQueryHandler(ICategoryRepository categoryRepository)
    {
        _categoryRepository = categoryRepository;
    }

    public async Task<List<CategoryDto>> Handle(GetCategoriesQuery request, CancellationToken cancellationToken)
    {
        var all = await _categoryRepository.GetAllCategoriesAsync(cancellationToken);
        var relevant = all.Where(c => c.Level <= 3).ToList();

        var lookupByParent = relevant
            .Where(c => c.ParentId.HasValue)
            .GroupBy(c => c.ParentId!.Value)
            .ToDictionary(g => g.Key, g => g.ToList());

        var roots = relevant.Where(c => c.Level == 1).OrderBy(c => c.Id).ToList();
        var result = new List<CategoryDto>();

        foreach (var root in roots)
        {
            List<CategoryDto>? level2Dtos = null;

            if (request.IncludeSubCategories && lookupByParent.TryGetValue(root.Id, out var level2List))
            {
                level2Dtos = level2List
                    .OrderBy(c => c.Name)
                    .Select(l2 =>
                    {
                        var level3Dtos = lookupByParent.TryGetValue(l2.Id, out var level3List)
                            ? level3List.OrderBy(c => c.Name).ToList().Adapt<List<CategoryDto>>()
                            : null;

                        return l2.Adapt<CategoryDto>() with { SubCategories = level3Dtos };
                    })
                    .ToList();
            }

            result.Add(root.Adapt<CategoryDto>() with { SubCategories = level2Dtos });
        }

        return result;
    }
}
