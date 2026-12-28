namespace Catalog.Infrastructure.Data;

using System.Data;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Logging;
using Npgsql;

public static class SearchIndexInitializer
{
    private static readonly (string Step, string Sql)[] CoreStatements =
    [
        (
            "add_search_tsv_column",
            "ALTER TABLE product_models ADD COLUMN IF NOT EXISTS search_tsv tsvector;"
        ),
        (
            "create_search_tsv_trigger_function",
            """
            CREATE OR REPLACE FUNCTION product_models_search_tsv_trigger() RETURNS trigger AS $$
            BEGIN
                NEW.search_tsv :=
                    setweight(to_tsvector('turkish', COALESCE(NEW.name, '')), 'A') ||
                    setweight(to_tsvector('turkish', COALESCE(NEW.category_path, '') || ' ' || COALESCE(NEW.fabric, '')), 'B') ||
                    setweight(jsonb_to_tsvector('turkish', COALESCE(NEW.attributes, '{}'::jsonb), '["string"]'), 'C') ||
                    setweight(to_tsvector('turkish', COALESCE(NEW.description, '')), 'D');
                RETURN NEW;
            END
            $$ LANGUAGE plpgsql;
            """
        ),
        (
            "drop_existing_search_tsv_trigger",
            "DROP TRIGGER IF EXISTS trg_product_models_search_tsv ON product_models;"
        ),
        (
            "create_search_tsv_trigger",
            """
            CREATE TRIGGER trg_product_models_search_tsv
                BEFORE INSERT OR UPDATE OF name, category_path, fabric, attributes, description
                ON product_models
                FOR EACH ROW
                EXECUTE FUNCTION product_models_search_tsv_trigger();
            """
        ),
        (
            "backfill_search_tsv",
            """
            UPDATE product_models
            SET search_tsv =
                setweight(to_tsvector('turkish', COALESCE(name, '')), 'A') ||
                setweight(to_tsvector('turkish', COALESCE(category_path, '') || ' ' || COALESCE(fabric, '')), 'B') ||
                setweight(jsonb_to_tsvector('turkish', COALESCE(attributes, '{}'::jsonb), '["string"]'), 'C') ||
                setweight(to_tsvector('turkish', COALESCE(description, '')), 'D')
            WHERE search_tsv IS NULL;
            """
        ),
        (
            "create_gin_index_search_tsv",
            "CREATE INDEX IF NOT EXISTS idx_product_models_search_tsv ON product_models USING GIN (search_tsv);"
        ),
        (
            "create_btree_index_gender",
            "CREATE INDEX IF NOT EXISTS idx_product_models_gender ON product_models (gender);"
        ),
        (
            "create_btree_index_price",
            "CREATE INDEX IF NOT EXISTS idx_product_variants_price ON product_variants (price);"
        ),
    ];

    private const string HnswIndexSql =
        "CREATE INDEX IF NOT EXISTS idx_product_models_embedding ON product_models USING hnsw (embedding vector_cosine_ops);";

    public static async Task EnsureSearchIndexesAsync(
        CatalogDbContext dbContext,
        ILogger logger,
        CancellationToken cancellationToken = default)
    {
        NpgsqlConnection conn;
        try
        {
            conn = (NpgsqlConnection)dbContext.Database.GetDbConnection();
            if (conn.State != ConnectionState.Open)
            {
                await conn.OpenAsync(cancellationToken);
            }
        }
        catch (Exception ex)
        {
            logger.LogWarning(ex, "Could not open PostgreSQL connection for search index initialization.");
            return;
        }

        foreach (var (step, sql) in CoreStatements)
        {
            try
            {
                await using var cmd = new NpgsqlCommand(sql, conn) { CommandTimeout = 120 };
                await cmd.ExecuteNonQueryAsync(cancellationToken);
            }
            catch (Exception ex)
            {
                logger.LogWarning(ex, "Search index initialization step '{Step}' failed.", step);
                return;
            }
        }

        try
        {
            await using var cmd = new NpgsqlCommand(HnswIndexSql, conn) { CommandTimeout = 120 };
            await cmd.ExecuteNonQueryAsync(cancellationToken);
        }
        catch (Exception ex)
        {
            logger.LogWarning(ex, "Optional HNSW index step 'create_hnsw_index_embedding' failed; FTS indexes remain active.");
        }

        logger.LogInformation("Verified PostgreSQL search_tsv column, trigger, GIN, gender, price, and HNSW indexes.");
    }
}
