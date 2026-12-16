import asyncio
import logging
import httpx
from langchain_core.tools import tool
from app.config import settings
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


@tool
async def search_products(query: str, colors: list[str] | None = None) -> dict:
    """Katalogda doğal dil + hibrit arama (Bi-Encoder + Türkçe FTS + Cross-Encoder Reranker) ve opsiyonel çoklu renk SQL filtresiyle ürün arar.

    Kullanıcı ürün aradığında, tavsiye veya hediye önerisi istediğinde çağır.
    Args:
        query: Kullanıcının aradığı ürün, cinsiyet, beden, fiyat veya kullanım amacını içeren net Türkçe arama metni
               (örn. "erkek siyah kışlık bot", "kadın günlük elbise 1500 TL altı").
        colors: Renk filtresi isteniyorsa, yalnızca `[Katalogdaki Mevcut Renkler]` listesinden öncelik sırasıyla
                seçilen tam renk ve en yakın 1–2 ton adı (ilk renk öncelikli varyant olur). Renk belirtilmemişse None bırak.
    """
    clean_colors = [c.strip() for c in (colors or []) if c and c.strip()]

    base_payload: dict = {
        "query": query,
        "limit": settings.search_limit,
        "rerankTopN": settings.search_rerank_top_n,
    }

    try:
        if clean_colors:
            filtered_payload = {**base_payload, "colors": clean_colors}
            raw_products = await _post_search(filtered_payload)
            if raw_products:
                products = [compact_product(p) for p in raw_products]
                return {"count": len(products), "products": products}

            # Auto-relax color filter once when strict SQL color matching returns 0 items
            raw_products = await _post_search(base_payload)
            products = [compact_product(p) for p in raw_products]
            return {
                "count": len(products),
                "products": products,
                "color_filter_relaxed": True,
            }

        raw_products = await _post_search(base_payload)
        products = [compact_product(p) for p in raw_products]
        return {"count": len(products), "products": products}
    except httpx.TimeoutException:
        logger.warning("Catalog.API search timed out | query=%r", query)
        return {
            "count": 0,
            "products": [],
            "error": "Katalog arama servisi zaman aşımına uğradı. Kullanıcıya biraz sonra tekrar denemesini söyle.",
        }
    except httpx.HTTPError as exc:
        logger.warning("Catalog.API search failed | query=%r | error=%s", query, exc)
        return {
            "count": 0,
            "products": [],
            "error": "Katalog servisine şu an ulaşılamıyor. Kullanıcıya geçici bir bağlantı sorunu olduğunu bildir.",
        }


@tool
async def get_product_details(product_id: str) -> dict:
    """Belirli bir ürünün tüm renk varyantlarını, her rengin kendi beden/numara seçeneklerini (S, M, XL, 43, Tek Beden vb.), fiyatını, stok durumunu, kumaşını ve her varyanta ait gerçek productId değerini tek çağrıda getirir.

    Kullanıcı daha önce önerilen bir ürünün farklı rengini, bedenini/numarasını, stok durumunu veya kumaş/detay bilgisini sorduğunda çağır.
    Args:
        product_id: Detayı ve varyantları sorgulanacak ürünün katalog ID'si (productId veya modelGroupId).
    """
    clean_id = (product_id or "").strip()
    if not clean_id:
        return {"found": False, "error": "Geçerli bir ürün ID'si belirtilmedi."}

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(f"{settings.catalog_api_url}/products/{clean_id}")
            if response.status_code == 404:
                return {
                    "found": False,
                    "product_id": clean_id,
                    "error": f"'{clean_id}' ID'li ürün katalogda bulunamadı.",
                }
            response.raise_for_status()
            return {"found": True, "product": compact_product_details(response.json())}
    except httpx.TimeoutException:
        logger.warning("Catalog.API product detail timed out | product_id=%r", clean_id)
        return {
            "found": False,
            "product_id": clean_id,
            "error": "Ürün detay servisi zaman aşımına uğradı. Kullanıcıya biraz sonra tekrar denemesini söyle.",
        }
    except httpx.HTTPError as exc:
        logger.warning("Catalog.API product detail failed | product_id=%r | error=%s", clean_id, exc)
        return {
            "found": False,
            "product_id": clean_id,
            "error": "Ürün detay servisine şu an ulaşılamıyor. Kullanıcıya geçici bir bağlantı sorunu olduğunu bildir.",
        }