import logging
import time

import httpx

from app.config import settings

logger = logging.getLogger("uvicorn.error")

_CACHE_TTL_SECONDS = 300.0
_ADULT_ROOTS = {"kadın", "kadin", "erkek"}
_DEFAULT_CATEGORIES = [
    "Tişört",
    "Gömlek",
    "Bluz",
    "Top",
    "Polo Tişört",
    "Atlet",
    "Kazak & Süveter",
    "Sweatshirt",
    "Hırka",
    "Pantolon",
    "Kot Pantolon",
    "Eşofman Altı",
    "Tayt",
    "Etek",
    "Elbise",
    "Abiye Elbise",
    "Şort",
    "Şort & Bermuda",
    "Kot Şort",
    "Mont",
    "Dış Giyim",
    "Blazer Ceket",
    "Ceket",
    "Suni Deri Ceket",
    "Kot Ceket",
    "Yelek",
    "Kimono",
    "Bere",
    "Atkı",
    "Eldiven",
    "Şapka",
    "Şal",
    "Çanta",
    "Kemer",
    "Çorap",
    "Küpe",
    "Takı",
    "Kravat & Papyon",
    "Saç Aksesuarları",
    "Pijama Takımı",
]

_cached_categories: list[str] | None = None
_cache_expires_at: float = 0.0


def _collect_leaf_names(nodes: list[dict], out: dict[str, str]) -> None:
    for node in nodes:
        if not isinstance(node, dict):
            continue
        subs = node.get("subCategories") or []
        is_leaf = bool(node.get("isLeaf")) or not subs
        if is_leaf:
            name = str(node.get("name") or "").strip()
            if name:
                out.setdefault(name.lower(), name)
        else:
            _collect_leaf_names(subs, out)


def parse_catalog_categories(payload: list[dict]) -> list[str]:
    """Extract deduplicated adult leaf category names from Catalog.API CategoryDto tree."""
    if not isinstance(payload, list):
        return []
    adult_roots = [
        node
        for node in payload
        if isinstance(node, dict) and str(node.get("name") or "").strip().lower() in _ADULT_ROOTS
    ]
    roots = adult_roots if adult_roots else payload

    deduped: dict[str, str] = {}
    _collect_leaf_names(roots, deduped)
    return sorted(deduped.values(), key=lambda s: s.lower())


async def get_catalog_categories() -> list[str]:
    """Fetch distinct adult leaf categories from Catalog.API with a 5-minute TTL cache."""
    global _cached_categories, _cache_expires_at

    now = time.monotonic()
    if _cached_categories is not None and now < _cache_expires_at:
        return _cached_categories

    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.get(
                f"{settings.catalog_api_url}/categories",
                params={"includeSub": "true"},
            )
            response.raise_for_status()
            categories = parse_catalog_categories(response.json())
            if categories:
                _cached_categories = categories
                _cache_expires_at = now + _CACHE_TTL_SECONDS
                return categories
    except Exception as exc:
        logger.warning("Failed to fetch catalog categories from Catalog.API: %s", exc)

    return list(_DEFAULT_CATEGORIES)

