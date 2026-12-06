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
        "productUrl": item.get("productUrl"),
    }
    return {k: v for k, v in compact.items() if v not in (None, [], {})}

