namespace Catalog.Infrastructure.Repositories;

using Catalog.Domain.Entities;
using Catalog.Domain.Interfaces;
using Catalog.Infrastructure.Data;
using Microsoft.EntityFrameworkCore;

public class ProductRepository : IProductRepository
{
    private readonly CatalogDbContext _context;

    public ProductRepository(CatalogDbContext context)
    {
        _context = context;
    }

    public async Task<Product?> GetByIdAsync(int id, CancellationToken cancellationToken = default)
    {
        return await _context.Products
            .AsNoTracking()
            .FirstOrDefaultAsync(p => p.Id == id, cancellationToken);
    }

    public async Task<(IReadOnlyList<Product> Items, IReadOnlyDictionary<int, string> CategoryNames, long TotalCount)> GetProductsAsync(
        int pageIndex,
        int pageSize,
        string? category = null,
        int? categoryId = null,
        string? searchTerm = null,
        string? sortBy = null,
        CancellationToken cancellationToken = default)
    {
        var query = from p in _context.Products.AsNoTracking()
                    join c in _context.Categories.AsNoTracking() on p.CategoryId equals c.Id into cats
                    from cat in cats.DefaultIfEmpty()
                    select new { Product = p, Category = cat };

        // 1. Kategori Filtresi
        if (categoryId.HasValue)
        {
            query = query.Where(x => x.Product.CategoryId == categoryId.Value);
        }
        else if (!string.IsNullOrWhiteSpace(category) && !category.Equals("all", StringComparison.OrdinalIgnoreCase))
        {
            var trimmedCat = category.Trim();
            query = query.Where(x => 
                (x.Category != null && (
                    EF.Functions.ILike(x.Category.Name, $"%{trimmedCat}%") || 
                    EF.Functions.ILike(x.Category.FullPath, $"%{trimmedCat}%")
                )) ||
                EF.Functions.ILike(x.Product.Name, $"%{trimmedCat}%")
            );
        }

        // 2. Arama Kelimesi Filtresi (isim veya marka içinde)
        if (!string.IsNullOrWhiteSpace(searchTerm))
        {
            var q = searchTerm.Trim();
            query = query.Where(x =>
                EF.Functions.ILike(x.Product.Name, $"%{q}%") ||
                (x.Product.Brand != null && EF.Functions.ILike(x.Product.Brand, $"%{q}%")) ||
                (x.Category != null && EF.Functions.ILike(x.Category.Name, $"%{q}%"))
            );
        }

        // 3. Sıralama
        query = sortBy switch
        {
            "price-asc" => query.OrderBy(x => x.Product.Price != null ? x.Product.Price.Amount : 0),
            "price-desc" => query.OrderByDescending(x => x.Product.Price != null ? x.Product.Price.Amount : 0),
            "rating" => query.OrderByDescending(x => x.Product.Rating ?? 0),
            "newest" => query.OrderByDescending(x => x.Product.Id),
            _ => query.OrderBy(x => x.Product.Id)
        };

        var totalCount = await query.LongCountAsync(cancellationToken);

        var pagedRows = await query
            .Skip((pageIndex - 1) * pageSize)
            .Take(pageSize)
            .Select(x => new { x.Product, CategoryName = x.Category != null ? x.Category.Name : "Genel" })
            .ToListAsync(cancellationToken);

        var items = pagedRows.Select(x => x.Product).ToList();
        var categoryNames = pagedRows
            .Where(x => x.Product.CategoryId.HasValue)
            .GroupBy(x => x.Product.CategoryId!.Value)
            .ToDictionary(g => g.Key, g => g.First().CategoryName);

        return (items, categoryNames, totalCount);
    }
}
