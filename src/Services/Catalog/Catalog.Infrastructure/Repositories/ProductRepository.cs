namespace Catalog.Infrastructure.Repositories;

using System.Data;
using System.Globalization;
using Catalog.Domain.Entities;
using Catalog.Domain.Interfaces;
using Catalog.Infrastructure.Data;
using Microsoft.EntityFrameworkCore;
using Npgsql;

public class ProductRepository : IProductRepository
{
    private readonly CatalogDbContext _context;

    public ProductRepository(CatalogDbContext context)
    {
        _context = context;
    }

    public async Task<ProductModel?> GetByIdAsync(string id, CancellationToken cancellationToken = default)
    {
        return await _context.ProductModels
            .AsNoTracking()
            .Include(m => m.Category)
            .Include(m => m.Variants)
            .FirstOrDefaultAsync(
                m => m.ModelGroupId == id ||
                     m.RepresentativeProductId == id ||
                     m.Variants.Any(v => v.ProductId == id),
                cancellationToken);
    }

    public async Task<(IReadOnlyList<ProductModel> Items, long TotalCount)> GetProductsAsync(
        int pageIndex,
        int pageSize,
        string? category = null,
        int? categoryId = null,
        string? gender = null,
        string? color = null,
        string? size = null,
        decimal? minPrice = null,
        decimal? maxPrice = null,
        string? searchTerm = null,
        string? sortBy = null,
        CancellationToken cancellationToken = default)
    {
        var query = _context.ProductModels
            .AsNoTracking()
            .Include(m => m.Category)
            .Include(m => m.Variants)
            .AsQueryable();

        if (categoryId.HasValue)
        {
            var catPath = await _context.Categories
                .AsNoTracking()
                .Where(c => c.Id == categoryId.Value)
                .Select(c => c.FullPath)
                .FirstOrDefaultAsync(cancellationToken);

            if (!string.IsNullOrWhiteSpace(catPath))
            {
                query = query.Where(m => m.CategoryId == categoryId.Value ||
                                         (m.CategoryPath != null && EF.Functions.ILike(m.CategoryPath, $"{catPath}%")));
            }
            else
            {
                query = query.Where(m => m.CategoryId == categoryId.Value);
            }
        }
        else if (!string.IsNullOrWhiteSpace(category) && !category.Equals("all", StringComparison.OrdinalIgnoreCase))
        {
            var c = category.Trim();
            query = query.Where(m =>
                (m.CategoryPath != null && EF.Functions.ILike(m.CategoryPath, $"%{c}%")) ||
                EF.Functions.ILike(m.Name, $"%{c}%"));
        }

        if (!string.IsNullOrWhiteSpace(gender))
        {
            var g = gender.Trim();
            query = query.Where(m => m.Gender != null && EF.Functions.ILike(m.Gender, g));
        }

        if (!string.IsNullOrWhiteSpace(color))
        {
            var col = color.Trim();
            query = query.Where(m => m.Variants.Any(v => v.Color != null && EF.Functions.ILike(v.Color, $"%{col}%")));
        }

        if (minPrice.HasValue)
        {
            query = query.Where(m => m.Variants.Any(v => v.Price >= minPrice.Value));
        }

        if (maxPrice.HasValue)
        {
            query = query.Where(m => m.Variants.Any(v => v.Price <= maxPrice.Value));
        }

        if (!string.IsNullOrWhiteSpace(searchTerm))
        {
            var q = searchTerm.Trim();
            query = query.Where(m =>
                EF.Functions.ILike(m.Name, $"%{q}%") ||
                (m.CategoryPath != null && EF.Functions.ILike(m.CategoryPath, $"%{q}%")) ||
                (m.Description != null && EF.Functions.ILike(m.Description, $"%{q}%")));
        }

        if (!string.IsNullOrWhiteSpace(size))
        {
            var matchingIds = await GetModelIdsBySizeAsync(size.Trim(), cancellationToken);
            query = query.Where(m => matchingIds.Contains(m.ModelGroupId));
        }

        query = sortBy switch
        {
            "price-asc" => query.OrderBy(m => m.Variants.Min(v => v.Price) ?? decimal.MaxValue),
            "price-desc" => query.OrderByDescending(m => m.Variants.Max(v => v.Price) ?? 0m),
            "newest" => query.OrderByDescending(m => m.CreatedAt),
            _ => query.OrderBy(m => m.ModelGroupId)
        };

        var totalCount = await query.LongCountAsync(cancellationToken);
        var items = await query
            .Skip((pageIndex - 1) * pageSize)
            .Take(pageSize)
            .ToListAsync(cancellationToken);

        return (items, totalCount);
    }

    private static void AppendSearchFilterPredicates(
        List<string> whereParts,
        List<NpgsqlParameter> parameters,
        string? gender,
        string? category,
        int? categoryId,
        string? color,
        string? size,
        decimal? minPrice,
        decimal? maxPrice,
        IReadOnlyList<string>? colors)
    {
        if (!string.IsNullOrWhiteSpace(gender))
        {
            whereParts.Add("pm.gender ILIKE @gender");
            parameters.Add(new("gender", gender.Trim()));
        }

        if (categoryId.HasValue)
        {
            whereParts.Add("(pm.category_id = @catId OR EXISTS (SELECT 1 FROM categories c WHERE c.id = @catId AND pm.category_path ILIKE c.full_path || '%'))");
            parameters.Add(new("catId", categoryId.Value));
        }
        else if (!string.IsNullOrWhiteSpace(category))
        {
            whereParts.Add("pm.category_path ILIKE @category");
            parameters.Add(new("category", $"%{category.Trim()}%"));
        }

        var variantParts = new List<string>();
        var colorTerms = new List<string>();
        var seenColors = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        if (!string.IsNullOrWhiteSpace(color) && seenColors.Add(color.Trim()))
        {
            colorTerms.Add(color.Trim());
        }
        if (colors is not null)
        {
            foreach (var c in colors)
            {
                if (!string.IsNullOrWhiteSpace(c) && seenColors.Add(c.Trim()))
                {
                    colorTerms.Add(c.Trim());
                }
            }
        }
        if (colorTerms.Count > 0)
        {
            var colorPredicates = new List<string>(colorTerms.Count);
            for (var i = 0; i < colorTerms.Count; i++)
            {
                var paramName = $"color{i}";
                colorPredicates.Add($"pv.color ILIKE @{paramName}");
                parameters.Add(new(paramName, $"%{colorTerms[i]}%"));
            }
            variantParts.Add($"({string.Join(" OR ", colorPredicates)})");
        }
        if (!string.IsNullOrWhiteSpace(size))
        {
            variantParts.Add("EXISTS (SELECT 1 FROM jsonb_array_elements_text(pv.sizes) AS s WHERE LOWER(s) = LOWER(@size))");
            parameters.Add(new("size", size.Trim()));
        }
        if (minPrice.HasValue)
        {
            variantParts.Add("pv.price >= @minPrice");
            parameters.Add(new("minPrice", minPrice.Value));
        }
        if (maxPrice.HasValue)
        {
            variantParts.Add("pv.price <= @maxPrice");
            parameters.Add(new("maxPrice", maxPrice.Value));
        }

        if (variantParts.Count > 0)
        {
            whereParts.Add($"EXISTS (SELECT 1 FROM product_variants pv WHERE pv.model_group_id = pm.model_group_id AND {string.Join(" AND ", variantParts)})");
        }
    }

    public async Task<IReadOnlyList<(string ModelGroupId, double Similarity)>> SearchVectorCandidatesAsync(
        float[] queryVector,
        int topK,
        string? gender = null,
        string? category = null,
        int? categoryId = null,
        string? color = null,
        string? size = null,
        decimal? minPrice = null,
        decimal? maxPrice = null,
        IReadOnlyList<string>? colors = null,
        CancellationToken cancellationToken = default)
    {
        var vectorLiteral = "[" + string.Join(",", queryVector.Select(x => x.ToString(CultureInfo.InvariantCulture))) + "]";

        var whereParts = new List<string> { "pm.embedding IS NOT NULL" };
        var parameters = new List<NpgsqlParameter>
        {
            new("vec", vectorLiteral),
            new("topK", topK),
        };
        AppendSearchFilterPredicates(whereParts, parameters, gender, category, categoryId, color, size, minPrice, maxPrice, colors);

        var sql = $"""
            SELECT pm.model_group_id,
                   1 - (pm.embedding <=> @vec::vector) AS similarity
            FROM product_models pm
            WHERE {string.Join(" AND ", whereParts)}
            ORDER BY pm.embedding <=> @vec::vector
            LIMIT @topK;
            """;

        var ranked = new List<(string, double)>(topK);
        var efSearch = Math.Clamp(Math.Max(topK, 100), 40, 1000);
        var conn = await GetOpenConnectionAsync(cancellationToken);
        await using var tx = await conn.BeginTransactionAsync(cancellationToken);

        await using (var efCmd = new NpgsqlCommand($"SET LOCAL hnsw.ef_search = {efSearch};", conn, tx))
        {
            await efCmd.ExecuteNonQueryAsync(cancellationToken);
        }

        // Enable pgvector 0.8+ iterative scan inside a savepoint so older versions degrade gracefully
        try
        {
            await using (var spCmd = new NpgsqlCommand("SAVEPOINT sp_hnsw_iter;", conn, tx))
            {
                await spCmd.ExecuteNonQueryAsync(cancellationToken);
            }
            await using (var iterCmd = new NpgsqlCommand("SET LOCAL hnsw.iterative_scan = relaxed_order;", conn, tx))
            {
                await iterCmd.ExecuteNonQueryAsync(cancellationToken);
            }
            await using (var relCmd = new NpgsqlCommand("RELEASE SAVEPOINT sp_hnsw_iter;", conn, tx))
            {
                await relCmd.ExecuteNonQueryAsync(cancellationToken);
            }
        }
        catch (PostgresException)
        {
            await using (var rbCmd = new NpgsqlCommand("ROLLBACK TO SAVEPOINT sp_hnsw_iter;", conn, tx))
            {
                await rbCmd.ExecuteNonQueryAsync(cancellationToken);
            }
            await using (var relCmd = new NpgsqlCommand("RELEASE SAVEPOINT sp_hnsw_iter;", conn, tx))
            {
                await relCmd.ExecuteNonQueryAsync(cancellationToken);
            }
        }

        await using (var cmd = new NpgsqlCommand(sql, conn, tx))
        {
            cmd.Parameters.AddRange(parameters.ToArray());
            await using var reader = await cmd.ExecuteReaderAsync(cancellationToken);
            while (await reader.ReadAsync(cancellationToken))
            {
                var mgid = reader.GetString(0);
                var sim = reader.IsDBNull(1) ? 0.0 : reader.GetDouble(1);
                ranked.Add((mgid, sim));
            }
        }

        await tx.CommitAsync(cancellationToken);
        return ranked;
    }

    public async Task<IReadOnlyList<(string ModelGroupId, double RankScore)>> SearchKeywordCandidatesAsync(
        string query,
        int topK,
        string? gender = null,
        string? category = null,
        int? categoryId = null,
        string? color = null,
        string? size = null,
        decimal? minPrice = null,
        decimal? maxPrice = null,
        IReadOnlyList<string>? colors = null,
        CancellationToken cancellationToken = default)
    {
        if (string.IsNullOrWhiteSpace(query))
        {
            return [];
        }

        var whereParts = new List<string>();
        var parameters = new List<NpgsqlParameter>
        {
            new("query", query.Trim()),
            new("topK", topK),
        };
        AppendSearchFilterPredicates(whereParts, parameters, gender, category, categoryId, color, size, minPrice, maxPrice, colors);
        whereParts.Add("q.tsq_or IS NOT NULL");
        whereParts.Add("pm.search_tsv @@ q.tsq_or");

        var sql = $"""
            WITH q AS (
                SELECT
                    plainto_tsquery('turkish', @query) AS tsq_and,
                    to_tsquery(
                        'turkish',
                        NULLIF(replace(plainto_tsquery('turkish', @query)::text, ''' & ''', ''' | '''), '')
                    ) AS tsq_or
            )
            SELECT
                pm.model_group_id,
                (
                    ts_rank(pm.search_tsv, q.tsq_or, 32)
                    + CASE WHEN pm.search_tsv @@ q.tsq_and THEN 1.0 ELSE 0.0 END
                ) AS rank_score
            FROM product_models pm, q
            WHERE {string.Join(" AND ", whereParts)}
            ORDER BY rank_score DESC
            LIMIT @topK;
            """;

        var results = new List<(string, double)>(topK);
        var conn = await GetOpenConnectionAsync(cancellationToken);
        await using var cmd = new NpgsqlCommand(sql, conn);
        cmd.Parameters.AddRange(parameters.ToArray());

        await using var reader = await cmd.ExecuteReaderAsync(cancellationToken);
        while (await reader.ReadAsync(cancellationToken))
        {
            var mgid = reader.GetString(0);
            var rankScore = reader.IsDBNull(1) ? 0.0 : reader.GetDouble(1);
            results.Add((mgid, rankScore));
        }

        return results;
    }

    public async Task<IReadOnlyDictionary<string, ProductModel>> GetModelsByIdsAsync(
        IReadOnlyList<string> modelGroupIds,
        CancellationToken cancellationToken = default)
    {
        if (modelGroupIds.Count == 0)
        {
            return new Dictionary<string, ProductModel>();
        }

        var models = await _context.ProductModels
            .AsNoTracking()
            .Include(m => m.Category)
            .Include(m => m.Variants)
            .Where(m => modelGroupIds.Contains(m.ModelGroupId))
            .ToListAsync(cancellationToken);

        return models.ToDictionary(m => m.ModelGroupId);
    }

    public async Task<IReadOnlyList<string>> GetDistinctColorsAsync(CancellationToken cancellationToken = default)
    {
        return await _context.ProductVariants
            .AsNoTracking()
            .Where(v => v.Color != null && v.Color.Trim() != "")
            .Select(v => v.Color!.Trim())
            .Distinct()
            .OrderBy(c => c)
            .ToListAsync(cancellationToken);
    }

    private async Task<List<string>> GetModelIdsBySizeAsync(string size, CancellationToken cancellationToken)
    {
        const string sql = @"
            SELECT DISTINCT model_group_id
            FROM product_variants
            WHERE EXISTS (
                SELECT 1 FROM jsonb_array_elements_text(sizes) AS s WHERE LOWER(s) = LOWER(@size)
            );";

        var ids = new List<string>();
        var conn = await GetOpenConnectionAsync(cancellationToken);
        await using var cmd = new NpgsqlCommand(sql, conn);
        cmd.Parameters.AddWithValue("size", size);

        await using var reader = await cmd.ExecuteReaderAsync(cancellationToken);
        while (await reader.ReadAsync(cancellationToken))
        {
            ids.Add(reader.GetString(0));
        }
        return ids;
    }

    private async Task<NpgsqlConnection> GetOpenConnectionAsync(CancellationToken cancellationToken)
    {
        var conn = (NpgsqlConnection)_context.Database.GetDbConnection();
        if (conn.State != ConnectionState.Open)
        {
            await conn.OpenAsync(cancellationToken);
        }
        return conn;
    }
}
