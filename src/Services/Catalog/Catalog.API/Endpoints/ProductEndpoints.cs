namespace Catalog.API.Endpoints;

using Catalog.Application.Common.DTOs;
using Catalog.Application.Products.Queries.GetProductById;
using Catalog.Application.Products.Queries.GetProducts;
using MediatR;

public static class ProductEndpoints
{
    public static IEndpointRouteBuilder MapProductEndpoints(this IEndpointRouteBuilder app)
    {
        var group = app.MapGroup("/products")
            .WithTags("Products");

        // 1. Ürünleri sayfalı ve filtrelenmiş olarak getir (Varsayılan 20 ürün)
        group.MapGet("/", async (
            ISender sender, 
            int? page = 1, 
            int? pageSize = 20, 
            string? category = null, 
            int? categoryId = null, 
            string? q = null, 
            string? sortBy = null, 
            CancellationToken ct = default) =>
        {
            var query = new GetProductsQuery(
                PageIndex: page ?? 1,
                PageSize: pageSize ?? 20,
                Category: category,
                CategoryId: categoryId,
                SearchTerm: q,
                SortBy: sortBy
            );

            var result = await sender.Send(query, ct);
            return Results.Ok(result);
        })
        .WithName("GetProducts")
        .WithSummary("Ürünleri 20'şerli sayfalı, filtreli (kategori, arama) ve sıralı olarak listeler.");

        // 2. Tekil ürün detayı
        group.MapGet("/{id:int}", async (int id, ISender sender, CancellationToken ct = default) =>
        {
            var result = await sender.Send(new GetProductByIdQuery(id), ct);
            return result is not null 
                ? Results.Ok(result) 
                : Results.NotFound(new { message = $"Product with ID {id} not found." });
        })
        .WithName("GetProductById")
        .WithSummary("ID'ye göre ürün detayını getirir.");

        return app;
    }
}
