"""Sitemap loader and O(new) set-diff URL stream for Koton product ingestion."""

from __future__ import annotations

import gzip
import json
import re
import threading
import time
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

import httpx

from app.config import DEFAULT_SITEMAP_CACHE

SITEMAP_INDEX_URL = "https://www.koton.com/sitemap.xml"
SITEMAP_PRODUCT_LOC_RE = re.compile(r"<loc>(https://www\.koton\.com/[^<]+)</loc>")
SITEMAP_FILE_RE = re.compile(r"<loc>(https://[^<]*sitemap-products-\d+\.xml\.gz)</loc>")
SITEMAP_PATH_RE = re.compile(r"^/([a-z0-9-]+-(\d{6,})(?:-\d+)?)/?$")
_CACHE_MAX_AGE_SECONDS = 24 * 3600


def _extract_product_id(url: str) -> str | None:
    match = SITEMAP_PATH_RE.match(urlparse(url).path.lower())
    return match.group(2) if match else None


def fetch_sitemap_product_urls(
    client: httpx.Client,
    index_url: str = SITEMAP_INDEX_URL,
    cache_path: Path = DEFAULT_SITEMAP_CACHE,
    refresh: bool = False,
    on_status: Callable[[str], None] | None = None,
) -> list[tuple[str, str]]:
    """Fetch and deduplicate all product URLs from Koton's S3 sitemaps with local caching."""
    if not refresh and cache_path.exists():
        age = time.time() - cache_path.stat().st_mtime
        if age < _CACHE_MAX_AGE_SECONDS:
            try:
                data = json.loads(cache_path.read_text(encoding="utf-8"))
                if isinstance(data, list) and data:
                    return [(str(u), str(pid)) for u, pid in data]
            except Exception:
                pass

    if on_status:
        on_status("downloading sitemap.xml index...")
    idx_resp = client.get(index_url, timeout=20.0)
    idx_resp.raise_for_status()
    sitemap_urls = SITEMAP_FILE_RE.findall(idx_resp.text)

    deduped: list[tuple[str, str]] = []
    seen_pids: set[str] = set()

    for idx, sm_url in enumerate(sitemap_urls, start=1):
        if on_status:
            on_status(f"downloading product sitemap {idx}/{len(sitemap_urls)}...")
        resp = client.get(sm_url, timeout=30.0)
        resp.raise_for_status()
        raw = gzip.decompress(resp.content) if resp.content[:2] == b"\x1f\x8b" else resp.content
        text = raw.decode("utf-8", errors="ignore")
        for url in SITEMAP_PRODUCT_LOC_RE.findall(text):
            pid = _extract_product_id(url)
            if pid and pid not in seen_pids:
                seen_pids.add(pid)
                deduped.append((url, pid))

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(deduped, ensure_ascii=False), encoding="utf-8")
    tmp.replace(cache_path)
    return deduped


class SitemapUrlStream:
    """In-memory URL queue containing only unseen product IDs from the sitemap."""

    def __init__(
        self,
        all_urls: list[tuple[str, str]],
        seen_ids: set[str],
        keywords: list[str] | None = None,
        stop_event: threading.Event | None = None,
    ) -> None:
        self.stop_event = stop_event
        self.blocked = False
        norm_kws = [k.strip().lower() for k in (keywords or []) if k and k.strip()]

        self.queue: list[tuple[str, str]] = []
        for url, pid in all_urls:
            if pid in seen_ids:
                continue
            if norm_kws:
                lower_url = url.lower()
                if not any(kw in lower_url for kw in norm_kws):
                    continue
            self.queue.append((url, pid))
        self.seen_ids = seen_ids
        self._cursor = 0

    def has_active_categories(self) -> bool:
        if self.stop_event and self.stop_event.is_set():
            return False
        return self._cursor < len(self.queue)

    def remaining(self) -> int:
        return max(0, len(self.queue) - self._cursor)

    def next_batch(self, max_urls: int) -> list[tuple[str, str]]:
        batch: list[tuple[str, str]] = []
        while len(batch) < max_urls and self._cursor < len(self.queue):
            if self.stop_event and self.stop_event.is_set():
                break
            url, pid = self.queue[self._cursor]
            self._cursor += 1
            if pid not in self.seen_ids:
                self.seen_ids.add(pid)
                batch.append((url, pid))
        return batch

    def save_state(self) -> None:
        # No separate pagination state needed; CSV + DB already track seen_ids
        return
