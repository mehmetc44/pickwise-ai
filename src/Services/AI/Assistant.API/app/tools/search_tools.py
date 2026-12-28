import asyncio
import logging
from typing import Literal
import httpx
from langchain_core.tools import tool
from app.config import settings
from app.helpers.filter_normalizer import (
    is_kids_product,
    is_kids_query,
    normalize_gender,
    normalize_price_range,
    normalize_search_mode,
    normalize_size,
)
from app.helpers.product_aliases import get_alias_map
from app.helpers.product_formatter import compact_product, compact_product_details

logger = logging.getLogger("uvicorn.error")

# Limit concurrent GPU-heavy hybrid search requests to prevent VRAM contention & timeouts
_SEARCH_SEMAPHORE = asyncio.Semaphore(2)


async def _post_search(payload: dict) -> list[dict]:
    """Execute a hybrid search request against Catalog.API under concurrency guard."""
    async with _SEARCH_SEMAPHORE:
        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(
                f"{settings.catalog_api_url}/products/search",
                json=payload,
            )
            response.raise_for_status()
            return response.json()


def _assign_aliases_to_products(products: list[dict]) -> list[dict]:
    alias_map = get_alias_map()
    if alias_map is None:
        return products
    out: list[dict] = []
    for p in products:
        pid = str(p.get("id") or "").strip()
        if pid:
            p = {**p, "id": alias_map.register(pid)}
        out.append(p)
    return out


def _assign_aliases_to_details(compact: dict) -> dict:
    alias_map = get_alias_map()
    if alias_map is None:
        return compact
    updated = {k: v for k, v in compact.items() if k != "modelGroupId"}
    pid = str(updated.get("id") or "").strip()
    if pid:
        updated["id"] = alias_map.register(pid)
    if isinstance(updated.get("variants"), list):
        new_variants: list[dict] = []
        for var in updated["variants"]:
            if isinstance(var, dict):
                vpid = str(var.get("productId") or "").strip()
                if vpid:
                    var = {**var, "productId": alias_map.register(vpid)}
                new_variants.append(var)
        updated["variants"] = new_variants
    return updated


def _filter_and_compact(
    raw_products: list[dict],
    *,
    allow_kids: bool,
    limit: int,
) -> list[dict]:
    """Filter kids/baby rows BEFORE compact_product strips full category paths, then slice."""
    filtered = (
        raw_products
        if allow_kids
        else [p for p in raw_products if not is_kids_product(p)]
    )
    return _assign_aliases_to_products([compact_product(p) for p in filtered[:limit]])


def _summarize_products(products: list[dict]) -> list[tuple]:
    return [
        (
            p.get("id"),
            str(p.get("name") or "")[:45],
            p.get("color"),
            p.get("price"),
            p.get("sizes"),
        )
        for p in products
    ]


def _summarize_variants(product: dict) -> list[tuple]:
    return [
        (
            v.get("productId"),
            v.get("color"),
            v.get("availability"),
            v.get("price"),
            len(v.get("sizes") or []),
        )
        for v in (product.get("variants") or [])
    ]


@tool
async def search_products(
    query: str,
    search_mode: Literal["balanced", "exact", "semantic"] = "balanced",
    category: str | None = None,
    colors: list[str] | None = None,
    gender: Literal["Kadın", "Erkek"] | None = None,
    size: str | None = None,
    min_price: float | None = None,
    max_price: float | None = None,
) -> dict:
    """Katalogda ürün arar.

    Args:
        query: Ürünü tanımlayan, istediğin ürünü bulmanı sağlayacak query. stil veya kumaş metni (cinsiyet, beden, fiyat ekleme).
        search_mode: Teknik kumaş/kesim için "exact", stil/ortam için "semantic", genel için "balanced".
        category: Katalog kategorilerinden eşleşen ad.
        colors: Katalog renklerinden eşleşen renkler.
        gender: Yalnızca kullanıcı belirttiyse "Kadın" veya "Erkek".
        size: Yalnızca kullanıcı belirttiyse beden/numara.
        min_price: Alt fiyat (TL).
        max_price: Üst fiyat (TL).
    """
    clean_search_mode = normalize_search_mode(search_mode)
    clean_category = (category or "").strip() or None
    clean_colors = [c.strip() for c in (colors or []) if c and c.strip()]
    clean_gender = normalize_gender(gender)
    clean_size = normalize_size(size)
    clean_min_price, clean_max_price = normalize_price_range(min_price, max_price)
    allow_kids = (clean_gender is None) and is_kids_query(query)
    fetch_limit = (
        min(settings.search_limit + 3, settings.search_rerank_top_n)
        if (not allow_kids and clean_gender is None)
        else settings.search_limit
    )

    base_payload: dict = {
        "query": query,
        "searchMode": clean_search_mode,
        "limit": fetch_limit,
        "rerankTopN": settings.search_rerank_top_n,
    }
    if clean_gender:
        base_payload["gender"] = clean_gender
    if clean_size:
        base_payload["size"] = clean_size
    if clean_min_price is not None:
        base_payload["minPrice"] = clean_min_price
    if clean_max_price is not None:
        base_payload["maxPrice"] = clean_max_price

    try:
        # Step 1: Try full payload (including category and colors when provided)
        full_payload = dict(base_payload)
        if clean_category:
            full_payload["category"] = clean_category
        if clean_colors:
            full_payload["colors"] = clean_colors

        logger.info("Tool search_products req | payload=%s", full_payload)
        raw_products = await _post_search(full_payload)
        products = _filter_and_compact(
            raw_products,
            allow_kids=allow_kids,
            limit=settings.search_limit,
        )
        if products:
            logger.info(
                "Tool search_products res | count=%d | relaxed_color=False | relaxed_category=False | items=%s",
                len(products),
                _summarize_products(products),
            )
            return {"count": len(products), "products": products}

        color_relaxed = False
        category_relaxed = False

        # Step 2: Relax ONLY colors while keeping category/gender/size/price intact
        if clean_colors:
            no_color_payload = dict(base_payload)
            if clean_category:
                no_color_payload["category"] = clean_category
            logger.info("Tool search_products color_relax retry | payload=%s", no_color_payload)
            raw_products = await _post_search(no_color_payload)
            color_relaxed = True
            products = _filter_and_compact(
                raw_products,
                allow_kids=allow_kids,
                limit=settings.search_limit,
            )
            if products:
                logger.info(
                    "Tool search_products res | count=%d | relaxed_color=True | relaxed_category=False | requested_colors=%s | items=%s",
                    len(products),
                    clean_colors,
                    _summarize_products(products),
                )
                return {
                    "count": len(products),
                    "products": products,
                    "color_filter_relaxed": True,
                    "requested_colors": clean_colors,
                    "note": (
                        f"Renk filtresi ({', '.join(clean_colors)}) eşleşmediği için gevşetildi; tekrar arama yapma."
                    ),
                }

        # Step 3: Relax category too (still keeping gender/size/price strict) if still empty
        if clean_category:
            logger.info("Tool search_products category_relax retry | payload=%s", base_payload)
            raw_products = await _post_search(base_payload)
            category_relaxed = True
            products = _filter_and_compact(
                raw_products,
                allow_kids=allow_kids,
                limit=settings.search_limit,
            )
            logger.info(
                "Tool search_products res | count=%d | relaxed_color=%s | relaxed_category=True | requested_category=%r | items=%s",
                len(products),
                color_relaxed,
                clean_category,
                _summarize_products(products),
            )
            result: dict = {
                "count": len(products),
                "products": products,
                "category_filter_relaxed": True,
                "requested_category": clean_category,
            }
            note = f"Kategori filtresi ('{clean_category}') eşleşmediği için gevşetildi"
            if color_relaxed:
                result["color_filter_relaxed"] = True
                result["requested_colors"] = clean_colors
                note += f", istenen renkler ({', '.join(clean_colors)}) bulunamadı"
            result["note"] = note + "; tekrar arama yapma."
            return result

        logger.info(
            "Tool search_products res | count=0 | relaxed_color=%s | relaxed_category=%s | items=[]",
            color_relaxed,
            category_relaxed,
        )
        return {"count": 0, "products": []}
    except httpx.TimeoutException:
        logger.warning("Catalog.API search timed out | query=%r", query)
        return {
            "count": 0,
            "products": [],
            "error": "Katalog arama zaman aşımına uğradı.",
        }
    except httpx.HTTPError as exc:
        logger.warning("Catalog.API search failed | query=%r | error=%s", query, exc)
        return {
            "count": 0,
            "products": [],
            "error": "Katalog servisine ulaşılamıyor.",
        }


@tool
async def get_product_details(product_id: str) -> dict:
    """Ürünün renk varyantlarını, bedenlerini, fiyatını ve stoğunu getirir.

    Args:
        product_id: Ürün kısa kodu (örn. P1) veya ID'si.
    """
    raw_id = (product_id or "").strip()
    alias_map = get_alias_map()
    clean_id = alias_map.resolve(raw_id) if alias_map is not None else raw_id
    if not clean_id:
        return {"found": False, "error": "Geçerli bir ürün ID'si belirtilmedi."}

    try:
        logger.info("Tool get_product_details req | product_id=%r (raw=%r)", clean_id, raw_id)
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(f"{settings.catalog_api_url}/products/{clean_id}")
            if response.status_code == 404:
                logger.info("Tool get_product_details res | product_id=%r | found=False (404)", clean_id)
                return {
                    "found": False,
                    "product_id": raw_id,
                    "error": f"'{raw_id}' katalogda bulunamadı.",
                }
            response.raise_for_status()
            compact = _assign_aliases_to_details(compact_product_details(response.json()))
            logger.info(
                "Tool get_product_details res | product_id=%r | found=True | name=%r | fabric=%r | variants=%s",
                clean_id,
                compact.get("name"),
                compact.get("fabric"),
                _summarize_variants(compact),
            )
            return {"found": True, "product": compact}
    except httpx.TimeoutException:
        logger.warning("Catalog.API product detail timed out | product_id=%r", clean_id)
        return {
            "found": False,
            "product_id": clean_id,
            "error": "Ürün detay servisi zaman aşımına uğradı.",
        }
    except httpx.HTTPError as exc:
        logger.warning("Catalog.API product detail failed | product_id=%r | error=%s", clean_id, exc)
        return {
            "found": False,
            "product_id": clean_id,
            "error": "Ürün detay servisine ulaşılamıyor.",
        }