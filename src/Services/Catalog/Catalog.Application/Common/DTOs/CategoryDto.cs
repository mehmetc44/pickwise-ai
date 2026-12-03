namespace Catalog.Application.Common.DTOs;

public record CategoryDto(
    int Id,
    string Name,
    string Slug,
    int? ParentId,
    short Level,
    string FullPath,
    bool IsLeaf,
    List<CategoryDto>? SubCategories = null
);
