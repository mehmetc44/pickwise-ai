"""Unified CLI for scraping, CSV embedding, PostgreSQL syncing, and catalog stats."""

from __future__ import annotations

import argparse
from pathlib import Path

from rich.console import Console
from rich.table import Table

from app.config import (
    DEFAULT_EMBEDDINGS_CSV,
    DEFAULT_MODELS_CSV,
    DEFAULT_VARIANTS_CSV,
    settings,
)
from app.db_sync import fetch_existing_product_ids, get_db_stats, update_database
from app.embedder import embed_csv_models, embed_pending_models
from app.scraper import run_scrape

console = Console()


def _print_stats() -> None:
    stats = get_db_stats()

    summary = Table(title="Catalog Database Summary", show_header=True, header_style="bold cyan")
    summary.add_column("Metric")
    summary.add_column("Value", justify="right")
    summary.add_row("Total models", str(stats["total_models"]))
    summary.add_row("Embedded models", str(stats["embedded_models"]))
    summary.add_row("Pending embeddings", str(stats["pending_embeddings"]))
    summary.add_row("Total variants", str(stats["total_variants"]))
    summary.add_row("Distinct colors", str(stats["distinct_colors"]))
    console.print(summary)

    genders = Table(title="Models by Gender", show_header=True, header_style="bold cyan")
    genders.add_column("Gender")
    genders.add_column("Models", justify="right")
    for gender, count in stats["genders"]:
        genders.add_row(gender, str(count))
    console.print(genders)

    cats = Table(title="Top 10 Categories", show_header=True, header_style="bold cyan")
    cats.add_column("Category Path")
    cats.add_column("Models", justify="right")
    for path, count in stats["top_categories"]:
        cats.add_row(path, str(count))
    console.print(cats)


def _run_scrape_cmd(args: argparse.Namespace) -> None:
    extra_seen: set[str] | None = None
    if args.seed_from_db:
        extra_seen = fetch_existing_product_ids()
    run_scrape(
        target_models=args.target,
        variants_path=Path(args.output).resolve(),
        models_path=Path(args.models_output).resolve(),
        categories=args.categories,
        workers=args.workers,
        delay=args.delay,
        no_resume=args.no_resume,
        extra_seen_ids=extra_seen,
        source=args.source,
        url_keywords=args.keywords,
        refresh_sitemap=args.refresh_sitemap,
    )


def _run_embed_csv_cmd(args: argparse.Namespace) -> None:
    models_csv = Path(getattr(args, "models_csv", getattr(args, "models_output", DEFAULT_MODELS_CSV))).resolve()
    embed_csv_models(
        models_csv=models_csv,
        embeddings_csv=Path(args.embeddings_csv).resolve(),
        batch_size=args.batch_size,
        retrieval_api_url=args.retrieval_url,
        force_all=args.force_all,
    )


def _run_sync_cmd(args: argparse.Namespace) -> None:
    emb_csv = Path(args.embeddings_csv).resolve() if args.embeddings_csv else None
    result = update_database(
        models_csv=Path(args.models_csv).resolve(),
        variants_csv=Path(args.variants_csv).resolve(),
        embeddings_csv=emb_csv,
    )
    console.print(
        f"[green]DB synced:[/green] {result['models_upserted']} models | "
        f"{result['variants_upserted']} variants | "
        f"{result['embeddings_applied']} embeddings applied | "
        f"{result['categories_synced']} categories | "
        f"{result['pending_embeddings']} pending embeddings"
    )


def _run_embed_db_cmd(args: argparse.Namespace) -> None:
    embed_pending_models(
        batch_size=args.batch_size,
        retrieval_api_url=args.retrieval_url,
        force_all=args.force_all,
    )


def _add_scrape_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--target", type=int, default=1000, help="Target unique model count.")
    parser.add_argument("--workers", type=int, default=6, help="Concurrent HTTP workers.")
    parser.add_argument("--delay", type=float, default=0.25, help="Per-request delay in seconds.")
    parser.add_argument("--categories", nargs="+", default=None, help="Specific category slugs.")
    parser.add_argument("--no-resume", action="store_true", help="Ignore existing CSV and state files.")
    parser.add_argument(
        "--seed-from-db",
        action="store_true",
        help="Skip product_ids already present in PostgreSQL.",
    )
    parser.add_argument("--source", choices=["sitemap", "categories"], default="sitemap", help="URL discovery source.")
    parser.add_argument("--keywords", nargs="+", default=None, help="Optional URL keyword filters for sitemap mode.")
    parser.add_argument("--refresh-sitemap", action="store_true", help="Re-download sitemap.xml cache from S3.")
    parser.add_argument("--output", type=str, default=str(DEFAULT_VARIANTS_CSV))
    parser.add_argument("--models-output", type=str, default=str(DEFAULT_MODELS_CSV))


def _add_sync_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--models-csv", type=str, default=str(DEFAULT_MODELS_CSV))
    parser.add_argument("--variants-csv", type=str, default=str(DEFAULT_VARIANTS_CSV))
    parser.add_argument("--embeddings-csv", type=str, default=str(DEFAULT_EMBEDDINGS_CSV))


def _add_embed_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--batch-size", type=int, default=settings.embed_batch_size)
    parser.add_argument("--retrieval-url", type=str, default=settings.retrieval_api_url)
    parser.add_argument("--force-all", action="store_true", help="Re-embed all models.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="catalog-ingestor",
        description="Scrape Koton products to CSV, embed via Retrieval.API, and sync to PostgreSQL.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_scrape = sub.add_parser("scrape", help="Scrape Koton products into data/*.csv.")
    _add_scrape_args(p_scrape)

    p_embed_csv = sub.add_parser("embed-csv", help="Embed data/koton_models.csv into data/koton_embeddings.csv.")
    p_embed_csv.add_argument("--models-csv", type=str, default=str(DEFAULT_MODELS_CSV))
    p_embed_csv.add_argument("--embeddings-csv", type=str, default=str(DEFAULT_EMBEDDINGS_CSV))
    _add_embed_args(p_embed_csv)

    p_sync = sub.add_parser("sync", help="UPSERT scraped CSVs (and embeddings CSV) into PostgreSQL.")
    _add_sync_args(p_sync)

    p_embed = sub.add_parser("embed", help="Embed pending models directly in PostgreSQL via Retrieval.API.")
    _add_embed_args(p_embed)

    p_all = sub.add_parser("all", help="Run full CSV-first pipeline: scrape -> embed-csv -> sync.")
    _add_scrape_args(p_all)
    _add_sync_args(p_all)
    _add_embed_args(p_all)

    sub.add_parser("stats", help="Display live PostgreSQL catalog statistics.")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    if args.command == "scrape":
        _run_scrape_cmd(args)
    elif args.command == "embed-csv":
        _run_embed_csv_cmd(args)
    elif args.command == "sync":
        _run_sync_cmd(args)
    elif args.command == "embed":
        _run_embed_db_cmd(args)
    elif args.command == "all":
        _run_scrape_cmd(args)
        _run_embed_csv_cmd(args)
        _run_sync_cmd(args)
    elif args.command == "stats":
        _print_stats()


if __name__ == "__main__":
    main()
