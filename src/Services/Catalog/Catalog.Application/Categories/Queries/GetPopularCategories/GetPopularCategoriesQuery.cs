namespace Catalog.Application.Categories.Queries.GetPopularCategories;

using Catalog.Application.Common.DTOs;
using Catalog.Domain.Interfaces;
using Mapster;
using MediatR;

public record GetPopularCategoriesQuery(int Limit = 8) : IRequest<List<CategoryDto>>;

public class GetPopularCategoriesQueryHandler : IRequestHandler<GetPopularCategoriesQuery, List<CategoryDto>>
{
    private readonly ICategoryRepository _categoryRepository;

    private static readonly string[] PriorityCategories =
    {
        "Elbise",
        "Abiye Elbise",
        "Tişört",
        "Bluz",
        "Etek",
        "Mont",
        "Çanta",
        "Koton Jeans"
    };

    public GetPopularCategoriesQueryHandler(ICategoryRepository categoryRepository)
    {
        _categoryRepository = categoryRepository;
    }

    public async Task<List<CategoryDto>> Handle(GetPopularCategoriesQuery request, CancellationToken cancellationToken)
    {
        var all = await _categoryRepository.GetAllCategoriesAsync(cancellationToken);
        var leaves = all.Where(c => c.Level == 3).ToList();
        var popularList = new List<CategoryDto>();
        var seenNames = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

        foreach (var name in PriorityCategories)
        {
            var matched = leaves.FirstOrDefault(r => r.Name.Equals(name, StringComparison.OrdinalIgnoreCase));
            if (matched is not null && seenNames.Add(matched.Name))
            {
                popularList.Add(matched.Adapt<CategoryDto>());
            }

            if (popularList.Count >= request.Limit)
            {
                break;
            }
        }

        if (popularList.Count < request.Limit)
        {
            foreach (var leaf in leaves)
            {
                if (seenNames.Add(leaf.Name))
                {
                    popularList.Add(leaf.Adapt<CategoryDto>());
                }

                if (popularList.Count >= request.Limit)
                {
                    break;
                }
            }
        }

        return popularList;
    }
}
