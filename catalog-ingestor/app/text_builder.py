"""Canonical text construction and hashing matching Catalog.API ProductTextBuilder."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping


def format_attributes(attrs: Any) -> str:
    """Format JSON string or dict attributes into a comma-separated key/value string."""
    if not attrs:
        return ""
    if isinstance(attrs, str):
        try:
            attrs = json.loads(attrs)
        except json.JSONDecodeError:
            return ""
    if not isinstance(attrs, dict):
        return ""
    return ", ".join(f"{k}: {v}" for k, v in attrs.items() if v)


def build_embedding_text(item: Mapping[str, Any]) -> str:
    """Build the exact Bi-Encoder input text matching Catalog.API ProductTextBuilder.cs."""
    attrs_str = format_attributes(item.get("attributes"))
    return (
        f"{item.get('name', '')} | "
        f"Kategori: {item.get('category_path', '')} | "
        f"Kumaş: {item.get('fabric', '')} | "
        f"Özellikler: {attrs_str} | "
        f"Açıklama: {item.get('description', '')}"
    )


def compute_content_hash(text: str) -> str:
    """Compute SHA1 hex digest matching existing product_models.content_hash values."""
    return hashlib.sha1(text.encode("utf-8")).hexdigest()

