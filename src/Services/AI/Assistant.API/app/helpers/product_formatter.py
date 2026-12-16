def compact_product(item: dict) -> dict:
    """Keep only LLM-relevant product fields to minimize token bloat."""
    description = item.get("description") or ""
    if len(description) > 240:
        description = description[:237].rstrip() + "..."

    compact = {
        "id": item.get("id"),
        "name": item.get("name"),
        "brand": item.get("brand"),
        "gender": item.get("gender"),
        "category": item.get("category"),
        "price": item.get("price"),
        "currency": item.get("currency"),
        "color": item.get("color"),
        "colors": item.get("colors"),
        "sizes": item.get("sizes"),
        "fabric": item.get("fabric"),
        "description": description or None,
        "attributes": item.get("attributes") or None,
    }
    return {k: v for k, v in compact.items() if v not in (None, [], {})}


def compact_product_details(item: dict) -> dict:
    """Keep compact model metadata and all color/size variants for variant lookup."""
    description = item.get("description") or ""
    if len(description) > 400:
        description = description[:397].rstrip() + "..."

    compact_variants = []
    for variant in item.get("variants") or []:
        if not isinstance(variant, dict):
            continue
        raw_variant = {
            "productId": variant.get("productId"),
            "color": variant.get("color"),
            "price": variant.get("price"),
            "currency": variant.get("currency"),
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
        "brand": item.get("brand"),
        "gender": item.get("gender"),
        "category": item.get("category"),
        "fabric": item.get("fabric"),
        "description": description or None,
        "attributes": item.get("attributes") or None,
        "variants": compact_variants,
    }
    return {k: v for k, v in compact.items() if v not in (None, [], {})}


