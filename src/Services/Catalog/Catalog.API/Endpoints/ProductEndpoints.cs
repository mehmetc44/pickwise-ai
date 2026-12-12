namespace Catalog.API.Endpoints;

using Catalog.Application.Common.DTOs;
using Catalog.Application.Products.Queries.GetColors;
using Catalog.Application.Products.Queries.GetProductById;
using Catalog.Application.Products.Queries.GetProducts;
using Catalog.Application.Products.Queries.SearchProducts;
using MediatR;

public static class ProductEndpoints
{
    public static IEndpointRouteBuilder MapProductEndpoints(this IEndpointRouteBuilder app)
    {
        var group = app.MapGroup("/products")
            .WithTags("Products");

        // 1. Hybrid search (Hard SQL filters + pgvector + Turkish FTS/RRF + Retrieval.API Cross-Encoder)
        group.MapPost("/search", async (
            SearchProductsRequest request,
            ISender sender,
            CancellationToken ct = default) =>
        {
            var query = new SearchProductsQuery(
                Query: request.Query,
                Limit: request.Limit,
                Offset: request.Offset,
                Gender: request.Gender,
                Category: request.Category,
                CategoryId: request.CategoryId,
                Color: request.Color,
                Size: request.Size,
                MinPrice: request.MinPrice,
                MaxPrice: request.MaxPrice,
                SearchMode: request.SearchMode,
                UseReranker: request.UseReranker,
                RerankTopN: request.RerankTopN,
                Colors: request.Colors
            );

            var result = await sender.Send(query, ct);
            return Results.Ok(result);
        })
        .WithName("SearchProducts")
        .WithSummary("Bi-Encoder, Türkçe FTS (RRF) ve Cross-Encoder Reranker ile hibrit ürün araması yapar.");

        // 2. Get paginated and filtered product models (default 20 models)
        group.MapGet("/", async (
            ISender sender,
            int? page = 1,
            int? pageSize = 20,
            string? category = null,
            int? categoryId = null,
            string? gender = null,
            string? color = null,
            string? size = null,
            decimal? minPrice = null,
            decimal? maxPrice = null,
            string? q = null,
            string? sortBy = null,
            CancellationToken ct = default) =>
        {
            var query = new GetProductsQuery(
                PageIndex: page ?? 1,
                PageSize: pageSize ?? 20,
                Category: category,
                CategoryId: categoryId,
                Gender: gender,
                Color: color,
                Size: size,
                MinPrice: minPrice,
                MaxPrice: maxPrice,
                SearchTerm: q,
                SortBy: sortBy
            );

            var result = await sender.Send(query, ct);
            return Results.Ok(result);
        })
        .WithName("GetProducts")
        .WithSummary("Ürün modellerini varyantlarıyla birlikte sayfalı, filtreli ve sıralı listeler.");

        // 3. List distinct product colors available in the catalog
        group.MapGet("/colors", async (ISender sender, CancellationToken ct = default) =>
        {
            var colors = await sender.Send(new GetColorsQuery(), ct);
            return Results.Ok(colors);
        })
        .WithName("GetProductColors")
        .WithSummary("Katalogda bulunan tüm benzersiz ürün renklerini listeler.");

        // 4. Get single product/model details (accepts product_id or model_group_id)
        group.MapGet("/{id}", async (string id, ISender sender, CancellationToken ct = default) =>
        {
            var result = await sender.Send(new GetProductByIdQuery(id), ct);
            return result is not null
                ? Results.Ok(result)
                : Results.NotFound(new { message = $"Product '{id}' not found." });
        })
        .WithName("GetProductById")
        .WithSummary("ProductId veya ModelGroupId ile ürün modelini ve tüm renk/beden varyantlarını getirir.");

        return app;
    }
}
