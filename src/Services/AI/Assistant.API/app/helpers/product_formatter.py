_REDUNDANT_ATTR_KEYS = {
    "dış",
    "dis",
    "kumaş",
    "kumas",
    "astar",
    "model bilgileri",
    "indigo ürün kullanım bilgisi",
}


def _norm_key(key: str) -> str:
    return key.replace("İ", "i").replace("I", "ı").lower().strip()


def _clean_attributes(attrs: dict | None) -> dict | None:
    if not isinstance(attrs, dict) or not attrs:
        return None
    cleaned = {
        k: v
        for k, v in attrs.items()
        if _norm_key(str(k)) not in _REDUNDANT_ATTR_KEYS and v not in (None, "", [], {})
    }
    return cleaned or None


def _leaf_category(category: str | None) -> str | None:
    if not category:
        return None
    return str(category).split(">")[-1].strip() or None


def _resolve_fabric(item: dict) -> str | None:
    fabric = (item.get("fabric") or "").strip()
    if fabric:
        return fabric
    raw_attrs = item.get("attributes")
    if isinstance(raw_attrs, dict):
        fallback = raw_attrs.get("Kumaş") or raw_attrs.get("Dış")
        if fallback:
            text = str(fallback).strip()
            if text:
                return text
    return None


def compact_product(item: dict) -> dict:
    """Keep only LLM-relevant product fields to minimize token bloat."""
    colors = item.get("colors")
    color = item.get("color") or (", ".join(str(c) for c in colors if c) if colors else None)

    compact = {
        "id": item.get("id"),
        "name": item.get("name"),
        "gender": item.get("gender"),
        "category": _leaf_category(item.get("category")),
        "price": item.get("price"),
        "color": color,
        "sizes": item.get("sizes"),
        "fabric": _resolve_fabric(item),
        "attributes": _clean_attributes(item.get("attributes")),
    }
    return {k: v for k, v in compact.items() if v not in (None, [], {}, "")}


def compact_product_details(item: dict) -> dict:
    """Keep compact model metadata and all color/size variants for variant lookup."""
    description = (item.get("description") or "").strip()
    if len(description) > 240:
        description = description[:237].rstrip() + "..."

    compact_variants = []
    for variant in item.get("variants") or []:
        if not isinstance(variant, dict):
            continue
        raw_variant = {
            "productId": variant.get("productId"),
            "color": variant.get("color"),
            "price": variant.get("price"),
            "availability": variant.get("availability"),
            "sizes": variant.get("sizes"),
        }
        cleaned_variant = {k: v for k, v in raw_variant.items() if v not in (None, [], "")}
        if cleaned_variant:
            compact_variants.append(cleaned_variant)

    compact = {
        "id": item.get("id"),
        "modelGroupId": item.get("modelGroupId"),
        "name": item.get("name"),
        "gender": item.get("gender"),
        "category": _leaf_category(item.get("category")),
        "fabric": _resolve_fabric(item),
        "description": description or None,
        "attributes": _clean_attributes(item.get("attributes")),
        "variants": compact_variants,
    }
    return {k: v for k, v in compact.items() if v not in (None, [], {}, "")}


