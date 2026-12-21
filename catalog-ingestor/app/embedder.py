"""Batch embedding client calling Retrieval.API (/embed) without local PyTorch."""

from __future__ import annotations

import csv
import json
import threading
import time
from pathlib import Path
from typing import Any, Callable

import httpx
from psycopg2.extras import execute_batch
from rich.console import Console
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeElapsedColumn,
)

from app.config import DEFAULT_EMBEDDINGS_CSV, DEFAULT_MODELS_CSV, settings
from app.db_sync import get_db_connection
from app.text_builder import build_embedding_text, compute_content_hash

csv.field_size_limit(10 * 1024 * 1024)

EMBEDDINGS_CSV_COLUMNS = ["model_group_id", "content_hash", "embedding"]
console = Console()


def _check_retrieval_api(client: httpx.Client, base_url: str) -> dict[str, Any]:
    """Verify Retrieval.API health and return server info metadata."""
    try:
        health = client.get(f"{base_url}/health", timeout=10.0)
        if health.status_code != 200:
            raise RuntimeError(
                f"Retrieval.API is not ready (GET /health returned {health.status_code})."
            )
        info_resp = client.get(f"{base_url}/info", timeout=10.0)
        info_resp.raise_for_status()
        return info_resp.json()
    except httpx.HTTPError as exc:
        raise RuntimeError(
            f"Cannot reach Retrieval.API at {base_url}. Start Retrieval.API first. ({exc})"
        ) from exc


def _embed_batch(client: httpx.Client, base_url: str, texts: list[str]) -> list[list[float]]:
    """Request normalized vectors from POST /embed with a single transient retry."""
    payload = {"inputs": texts, "normalize": True, "truncate": True}
    for attempt in range(2):
        try:
            resp = client.post(f"{base_url}/embed", json=payload, timeout=120.0)
            resp.raise_for_status()
            vectors = resp.json()
            if len(vectors) != len(texts):
                raise RuntimeError(
                    f"Vector count mismatch from /embed: sent {len(texts)}, got {len(vectors)}."
                )
            return vectors
        except httpx.HTTPError:
            if attempt == 0:
                time.sleep(2.0)
                continue
            raise
    raise RuntimeError("Unreachable retry state")


def load_csv_embeddings(embeddings_csv: Path = DEFAULT_EMBEDDINGS_CSV) -> dict[str, tuple[str, str]]:
    """Load precomputed embeddings CSV as {model_group_id: (content_hash, vector_json)}."""
    if not embeddings_csv.exists():
        return {}
    result: dict[str, tuple[str, str]] = {}
    with embeddings_csv.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            mgid = (row.get("model_group_id") or "").strip()
            c_hash = (row.get("content_hash") or "").strip()
            vec = (row.get("embedding") or "").strip()
            if mgid and c_hash and vec:
                result[mgid] = (c_hash, vec)
    return result


def save_csv_embeddings(
    embeddings: dict[str, tuple[str, str]],
    embeddings_csv: Path = DEFAULT_EMBEDDINGS_CSV,
) -> None:
    """Atomically write {model_group_id: (content_hash, vector_json)} to CSV."""
    embeddings_csv.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = embeddings_csv.with_suffix(".csv.tmp")
    with tmp_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=EMBEDDINGS_CSV_COLUMNS)
        writer.writeheader()
        for mgid, (c_hash, vec_json) in embeddings.items():
            writer.writerow({
                "model_group_id": mgid,
                "content_hash": c_hash,
                "embedding": vec_json,
            })
    tmp_path.replace(embeddings_csv)


def embed_csv_models(
    models_csv: Path = DEFAULT_MODELS_CSV,
    embeddings_csv: Path = DEFAULT_EMBEDDINGS_CSV,
    batch_size: int | None = None,
    retrieval_api_url: str | None = None,
    force_all: bool = False,
    stop_event: threading.Event | None = None,
    on_progress: Callable[[int, int, str], None] | None = None,
    use_console_progress: bool = True,
) -> dict[str, Any]:
    """Embed models from models_csv via Retrieval.API and save vectors into embeddings_csv."""
    if not models_csv.exists():
        raise FileNotFoundError(f"Models CSV not found: {models_csv}. Run scraping first.")

    with models_csv.open("r", encoding="utf-8", newline="") as f:
        model_rows = list(csv.DictReader(f))

    existing = {} if force_all else load_csv_embeddings(embeddings_csv)
    pending: list[tuple[str, str, str]] = []
    skipped = 0

    for row in model_rows:
        mgid = (row.get("model_group_id") or "").strip()
        if not mgid:
            continue
        text = build_embedding_text(row)
        c_hash = compute_content_hash(text)
        cached = existing.get(mgid)
        if not force_all and cached is not None and cached[0] == c_hash:
            skipped += 1
            continue
        pending.append((mgid, c_hash, text))

    total_models = len(model_rows)
    if on_progress:
        on_progress(skipped, total_models, f"{len(pending)} models queued for embedding")

    if not pending:
        if use_console_progress:
            console.print("[green]All CSV models already have up-to-date embeddings.[/green]")
        return {
            "total_models": total_models,
            "skipped": skipped,
            "embedded": 0,
            "stopped": False,
        }

    base_url = (retrieval_api_url or settings.retrieval_api_url).rstrip("/")
    requested_batch = batch_size or settings.embed_batch_size
    embedded_count = 0
    stopped = False

    with httpx.Client() as client:
        info = _check_retrieval_api(client, base_url)
        max_batch = int(info.get("max_batch") or 64)
        effective_batch = max(1, min(requested_batch, max_batch))
        if use_console_progress:
            console.print(
                f"[cyan]Retrieval.API connected:[/cyan] model={info.get('embed_model_id')} | "
                f"device={info.get('embed_device')} | batch_size={effective_batch}"
            )

        progress: Progress | None = None
        task_id: Any = None
        if use_console_progress:
            progress = Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                BarColumn(),
                MofNCompleteColumn(),
                TimeElapsedColumn(),
                console=console,
            )
            progress.start()
            task_id = progress.add_task("Embedding CSV models", total=len(pending))

        batches_since_save = 0
        try:
            for start in range(0, len(pending), effective_batch):
                if stop_event and stop_event.is_set():
                    stopped = True
                    break

                chunk = pending[start : start + effective_batch]
                texts = [item[2] for item in chunk]
                vectors = _embed_batch(client, base_url, texts)

                for (mgid, c_hash, _), vec in zip(chunk, vectors):
                    existing[mgid] = (c_hash, json.dumps([round(float(x), 6) for x in vec]))

                embedded_count += len(chunk)
                batches_since_save += 1

                if progress is not None and task_id is not None:
                    progress.update(task_id, advance=len(chunk))
                if on_progress:
                    on_progress(
                        skipped + embedded_count,
                        total_models,
                        f"embedded {embedded_count}/{len(pending)} pending models",
                    )

                if batches_since_save >= 5:
                    save_csv_embeddings(existing, embeddings_csv)
                    batches_since_save = 0
        finally:
            if progress is not None:
                progress.stop()
            save_csv_embeddings(existing, embeddings_csv)

    if use_console_progress:
        status_label = "Stopped & saved" if stopped else "Saved"
        console.print(
            f"[green]{status_label}:[/green] {embedded_count} new embeddings -> {embeddings_csv} "
            f"(skipped {skipped})"
        )

    return {
        "total_models": total_models,
        "skipped": skipped,
        "embedded": embedded_count,
        "stopped": stopped,
    }


def embed_pending_models(
    batch_size: int | None = None,
    retrieval_api_url: str | None = None,
    force_all: bool = False,
) -> int:
    """Embed pending product_models rows directly in PostgreSQL via Retrieval.API."""
    base_url = (retrieval_api_url or settings.retrieval_api_url).rstrip("/")
    requested_batch = batch_size or settings.embed_batch_size

    with httpx.Client() as client:
        info = _check_retrieval_api(client, base_url)
        max_batch = int(info.get("max_batch") or 64)
        effective_batch = max(1, min(requested_batch, max_batch))
        console.print(
            f"[cyan]Retrieval.API connected:[/cyan] model={info.get('embed_model_id')} | "
            f"device={info.get('embed_device')} | batch_size={effective_batch}"
        )

        conn = get_db_connection()
        try:
            with conn.cursor() as cur:
                where_clause = "" if force_all else "WHERE embedding IS NULL"
                cur.execute(
                    f"""
                    SELECT model_group_id, name, category_path, fabric, attributes::text, description
                    FROM product_models
                    {where_clause};
                    """
                )
                pending = cur.fetchall()

            if not pending:
                console.print("[green]No models pending embedding.[/green]")
                return 0

            total_embedded = 0
            with Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                BarColumn(),
                MofNCompleteColumn(),
                TimeElapsedColumn(),
                console=console,
            ) as progress:
                task_id = progress.add_task("Embedding models", total=len(pending))

                for start in range(0, len(pending), effective_batch):
                    chunk = pending[start : start + effective_batch]
                    texts = [
                        build_embedding_text({
                            "name": row[1] or "",
                            "category_path": row[2] or "",
                            "fabric": row[3] or "",
                            "attributes": row[4] or "{}",
                            "description": row[5] or "",
                        })
                        for row in chunk
                    ]
                    vectors = _embed_batch(client, base_url, texts)
                    updates = [(vec, row[0]) for vec, row in zip(vectors, chunk)]

                    with conn.cursor() as cur:
                        execute_batch(
                            cur,
                            "UPDATE product_models SET embedding = %s::vector, updated_at = NOW() "
                            "WHERE model_group_id = %s;",
                            updates,
                            page_size=250,
                        )
                    conn.commit()
                    total_embedded += len(updates)
                    progress.update(task_id, advance=len(updates))

            with conn.cursor() as cur:
                cur.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_product_models_embedding
                    ON product_models USING hnsw (embedding vector_cosine_ops);
                    """
                )
            conn.commit()
            console.print(f"[green]Embedded and saved {total_embedded} models to PostgreSQL.[/green]")
            return total_embedded
        finally:
            conn.close()
