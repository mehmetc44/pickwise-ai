import re

_GENDER_ALIASES: dict[str, str] = {
    "kadın": "Kadın",
    "kadin": "Kadın",
    "bayan": "Kadın",
    "female": "Kadın",
    "woman": "Kadın",
    "women": "Kadın",
    "erkek": "Erkek",
    "bay": "Erkek",
    "male": "Erkek",
    "man": "Erkek",
    "men": "Erkek",
}

_SIZE_ALIASES: dict[str, str] = {
    "tek beden": "Tek Beden",
    "tek": "Tek Beden",
    "standart": "Tek Beden",
    "standard": "Tek Beden",
    "std": "Tek Beden",
    "one size": "Tek Beden",
    "onesize": "Tek Beden",
    "os": "Tek Beden",
    "xxs": "XXS",
    "2xs": "XXS",
    "xs": "XS",
    "extra small": "XS",
    "s": "S",
    "small": "S",
    "m": "M",
    "medium": "M",
    "orta": "M",
    "l": "L",
    "large": "L",
    "xl": "XL",
    "extra large": "XL",
    "xxl": "XXL",
    "2xl": "XXL",
    "3xl": "3XL",
    "xxxl": "3XL",
}

_SIZE_SUFFIX_RE = re.compile(r"\s*(beden|numara|no\.?|size)$", re.IGNORECASE)


def normalize_gender(value: str | None) -> str | None:
    """Normalize gender filter to exact catalog values ('Kadın' or 'Erkek')."""
    if not value:
        return None
    key = " ".join(value.strip().lower().split())
    return _GENDER_ALIASES.get(key)


def normalize_size(value: str | None) -> str | None:
    """Normalize clothing/shoe size strings to match catalog variant sizes."""
    if not value:
        return None

    compact = " ".join(value.strip().split())
    if not compact:
        return None

    lower_key = compact.lower()
    if lower_key in _SIZE_ALIASES:
        return _SIZE_ALIASES[lower_key]

    stripped = _SIZE_SUFFIX_RE.sub("", compact).strip()
    if not stripped:
        return None

    stripped_key = stripped.lower()
    if stripped_key in _SIZE_ALIASES:
        return _SIZE_ALIASES[stripped_key]

    return stripped.upper()


def normalize_price_range(
    min_price: float | None,
    max_price: float | None,
) -> tuple[float | None, float | None]:
    """Sanitize optional price bounds and swap them if inverted."""
    clean_min = round(float(min_price), 2) if min_price is not None and min_price > 0 else None
    clean_max = round(float(max_price), 2) if max_price is not None and max_price > 0 else None

    if clean_min is not None and clean_max is not None and clean_min > clean_max:
        clean_min, clean_max = clean_max, clean_min

    return clean_min, clean_max