using Catalog.Domain.Entities;
using Microsoft.EntityFrameworkCore;
using System.Text.Json;

namespace Catalog.Infrastructure.Data;

public class CatalogDbContext : DbContext
{
    public CatalogDbContext(DbContextOptions<CatalogDbContext> options) : base(options)
    {
    }

    public DbSet<Category> Categories => Set<Category>();
    public DbSet<ProductModel> ProductModels => Set<ProductModel>();
    public DbSet<ProductVariant> ProductVariants => Set<ProductVariant>();

    protected override void OnModelCreating(ModelBuilder modelBuilder)
    {
        base.OnModelCreating(modelBuilder);

        modelBuilder.HasPostgresExtension("vector");

        modelBuilder.Entity<Category>(builder =>
        {
            builder.ToTable("categories");

            builder.HasKey(c => c.Id);
            builder.Property(c => c.Id).HasColumnName("id").UseIdentityAlwaysColumn();

            builder.Property(c => c.ParentId).HasColumnName("parent_id");
            builder.Property(c => c.Name).HasColumnName("name").IsRequired();
            builder.Property(c => c.Slug).HasColumnName("slug").IsRequired();
            builder.Property(c => c.Level).HasColumnName("level").IsRequired();
            builder.Property(c => c.FullPath).HasColumnName("full_path").IsRequired();
            builder.Property(c => c.IsLeaf).HasColumnName("is_leaf").HasDefaultValue(false);
        });

        modelBuilder.Entity<ProductModel>(builder =>
        {
            builder.ToTable("product_models");

            builder.HasKey(m => m.ModelGroupId);
            builder.Property(m => m.ModelGroupId).HasColumnName("model_group_id");
            builder.Property(m => m.RepresentativeProductId).HasColumnName("representative_product_id");
            builder.Property(m => m.CategoryId).HasColumnName("category_id");
            builder.Property(m => m.Name).HasColumnName("name").IsRequired();
            builder.Property(m => m.Brand).HasColumnName("brand");
            builder.Property(m => m.Gender).HasColumnName("gender");
            builder.Property(m => m.CategoryPath).HasColumnName("category_path");
            builder.Property(m => m.Description).HasColumnName("description");
            builder.Property(m => m.Fabric).HasColumnName("fabric");
            builder.Property(m => m.ContentHash).HasColumnName("content_hash").IsRequired();
            builder.Property(m => m.CreatedAt).HasColumnName("created_at");
            builder.Property(m => m.UpdatedAt).HasColumnName("updated_at");

            builder.Property(m => m.Attributes)
                   .HasColumnName("attributes")
                   .HasColumnType("jsonb")
                   .HasConversion(
                       v => JsonSerializer.Serialize(v, (JsonSerializerOptions?)null),
                       v => string.IsNullOrWhiteSpace(v)
                           ? new Dictionary<string, string>()
                           : JsonSerializer.Deserialize<Dictionary<string, string>>(v, (JsonSerializerOptions?)null) ?? new Dictionary<string, string>());

            builder.Property(m => m.Embedding)
                   .HasColumnName("embedding")
                   .HasColumnType("vector(768)")
                   .HasConversion(
                       v => v == null ? null : new Pgvector.Vector(v),
                       v => v == null ? null : v.ToArray());

            builder.HasOne(m => m.Category)
                   .WithMany()
                   .HasForeignKey(m => m.CategoryId);

            builder.HasMany(m => m.Variants)
                   .WithOne(v => v.Model)
                   .HasForeignKey(v => v.ModelGroupId);
        });

        modelBuilder.Entity<ProductVariant>(builder =>
        {
            builder.ToTable("product_variants");

            builder.HasKey(v => v.ProductId);
            builder.Property(v => v.ProductId).HasColumnName("product_id");
            builder.Property(v => v.ModelGroupId).HasColumnName("model_group_id").IsRequired();
            builder.Property(v => v.Sku).HasColumnName("sku");
            builder.Property(v => v.Color).HasColumnName("color");
            builder.Property(v => v.Price).HasColumnName("price");
            builder.Property(v => v.Currency).HasColumnName("currency");
            builder.Property(v => v.Availability).HasColumnName("availability");
            builder.Property(v => v.ProductUrl).HasColumnName("product_url");
            builder.Property(v => v.UpdatedAt).HasColumnName("updated_at");

            builder.Property(v => v.Sizes)
                   .HasColumnName("sizes")
                   .HasColumnType("jsonb")
                   .HasConversion(
                       v => JsonSerializer.Serialize(v, (JsonSerializerOptions?)null),
                       v => string.IsNullOrWhiteSpace(v)
                           ? new List<string>()
                           : JsonSerializer.Deserialize<List<string>>(v, (JsonSerializerOptions?)null) ?? new List<string>());

            builder.Property(v => v.Images)
                   .HasColumnName("images")
                   .HasColumnType("jsonb")
                   .HasConversion(
                       v => JsonSerializer.Serialize(v, (JsonSerializerOptions?)null),
                       v => string.IsNullOrWhiteSpace(v)
                           ? new List<string>()
                           : JsonSerializer.Deserialize<List<string>>(v, (JsonSerializerOptions?)null) ?? new List<string>());
        });
    }
}
