"""URL-slug color recovery to fix Koton's coarse JSON-LD color bucketing."""

from __future__ import annotations

import re
from urllib.parse import urlparse

_SLUG_ID_RE = re.compile(r"^/([a-z0-9-]+)-\d{6,}/?$")

# Multi-token sub-color suffixes checked before single-token matches
_MULTI_TOKEN_SUB_COLORS: tuple[tuple[str, str], ...] = (
    ("koyu-gri", "Antrasit"),
    ("kirik-beyaz", "Ekru"),
    ("asker-yesili", "Haki"),
)

# Specific sub-colors that override coarse JSON-LD buckets (e.g. Antrasit -> Siyah)
_SINGLE_TOKEN_SUB_COLORS: dict[str, str] = {
    "antrasit": "Antrasit",
    "fume": "Antrasit",
    "haki": "Haki",
    "vizon": "Vizon",
    "tas": "Vizon",
    "taupe": "Vizon",
    "indigo": "İndigo",
    "taba": "Taba",
    "camel": "Taba",
    "karamel": "Taba",
    "petrol": "Petrol",
    "kiremit": "Kiremit",
    "terracotta": "Kiremit",
    "bej": "Bej",
    "kum": "Bej",
    "ekru": "Ekru",
    "krem": "Ekru",
    "lacivert": "Lacivert",
    "bordo": "Bordo",
    "visne": "Bordo",
    "murdum": "Bordo",
}

# Fallback base colors used only when raw JSON-LD color is empty
_BASE_COLORS: dict[str, str] = {
    "siyah": "Siyah",
    "beyaz": "Beyaz",
    "gri": "Gri",
    "kahve": "Kahve",
    "kahverengi": "Kahve",
    "mavi": "Mavi",
    "yesil": "Yeşil",
    "kirmizi": "Kırmızı",
    "mor": "Mor",
    "pembe": "Pembe",
    "sari": "Sarı",
    "turuncu": "Turuncu",
}


def _extract_slug(product_url: str | None) -> str:
    if not product_url:
        return ""
    path = urlparse(product_url).path.lower()
    match = _SLUG_ID_RE.match(path)
    if match:
        return match.group(1)
    # Fallback for unexpected URL shapes without trailing numeric ID
    return path.strip("/").rsplit("/", 1)[-1]


def resolve_color(raw_color: str | None, product_url: str | None) -> str:
    """Recover canonical sub-color from the product URL slug when available.

    Koton's JSON-LD frequently collapses nuanced colors (e.g. Antrasit, Haki,
    İndigo, Vizon, Taba, Petrol, Kiremit) into coarse parent buckets like Siyah,
    Gri, Yeşil, Mavi, or Kahve. Checking the URL suffix before the numeric ID
    preserves the true color at scrape and sync time.
    """
    cleaned_raw = re.sub(r"\s+", " ", raw_color or "").strip()
    slug = _extract_slug(product_url)

    if slug:
        for suffix, canonical in _MULTI_TOKEN_SUB_COLORS:
            if slug == suffix or slug.endswith(f"-{suffix}"):
                return canonical

        last_token = slug.rsplit("-", 1)[-1]
        if last_token in _SINGLE_TOKEN_SUB_COLORS:
            return _SINGLE_TOKEN_SUB_COLORS[last_token]

        if not cleaned_raw and last_token in _BASE_COLORS:
            return _BASE_COLORS[last_token]

    return cleaned_raw

