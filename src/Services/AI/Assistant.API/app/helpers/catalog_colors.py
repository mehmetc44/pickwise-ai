import logging
import time

import httpx

from app.config import settings

logger = logging.getLogger("uvicorn.error")

_CACHE_TTL_SECONDS = 300.0
_DEFAULT_COLORS = [
    "Siyah",
    "Kahve",
    "Ekru",
    "Lacivert",
    "Yeşil",
    "Bordo",
    "Gri",
    "Mor",
    "Pembe",
    "Mavi",
    "Kırmızı",
    "Beyaz",
    "Sarı",
    "Turuncu",
]

_cached_colors: list[str] | None = None
_cache_expires_at: float = 0.0


async def get_catalog_colors() -> list[str]:
    """Fetch distinct product colors from Catalog.API with a 5-minute TTL cache."""
    global _cached_colors, _cache_expires_at

    now = time.monotonic()
    if _cached_colors is not None and now < _cache_expires_at:
        return _cached_colors

    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.get(f"{settings.catalog_api_url}/products/colors")
            response.raise_for_status()
            data = response.json()
            if isinstance(data, list):
                colors = [str(c).strip() for c in data if str(c).strip()]
                if colors:
                    _cached_colors = colors
                    _cache_expires_at = now + _CACHE_TTL_SECONDS
                    return colors
    except Exception as exc:
        logger.warning("Failed to fetch catalog colors from Catalog.API: %s", exc)

    return list(_DEFAULT_COLORS)

