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

_SEARCH_MODE_ALIASES: dict[str, str] = {
    "exact": "exact",
    "keyword": "exact",
    "lexical": "exact",
    "tam": "exact",
    "kesin": "exact",
    "semantic": "semantic",
    "vector": "semantic",
    "anlamsal": "semantic",
    "stil": "semantic",
    "vibe": "semantic",
    "balanced": "balanced",
    "hybrid": "balanced",
    "dengeli": "balanced",
    "hibrit": "balanced",
    "default": "balanced",
}

_SIZE_SUFFIX_RE = re.compile(r"\s*(beden|numara|no\.?|size)$", re.IGNORECASE)
_KIDS_QUERY_MARKERS = (
    "çocuk",
    "cocuk",
    "bebek",
    "oğlan",
    "oglan",
    "kızım",
    "kizim",
    "oğlum",
    "oglum",
    "çocuğum",
    "cocugum",
    "bebeğim",
    "bebegim",
    "yeğen",
    "yegen",
    "kids",
    "baby",
    "junior",
    "kreş",
    "kres",
    "okul öncesi",
    "okul oncesi",
)
_KIDS_AGE_RE = re.compile(r"\b\d+\s*[-–]?\s*\d*\s*(yaş|yas|aylık|aylik)\b")
_KIDS_PRODUCT_MARKERS = ("çocuk", "cocuk", "bebek")


def _tr_lower(text: str) -> str:
    return text.replace("İ", "i").replace("I", "ı").lower()


def is_kids_query(query: str | None) -> bool:
    """Return True when the search query explicitly targets kids or baby items."""
    if not query:
        return False
    lower = _tr_lower(query)
    return any(marker in lower for marker in _KIDS_QUERY_MARKERS) or bool(_KIDS_AGE_RE.search(lower))


def is_kids_product(item: dict) -> bool:
    """Return True when a raw catalog product belongs to kids or baby segments."""
    gender = _tr_lower(str(item.get("gender") or ""))
    category = _tr_lower(str(item.get("category") or ""))
    return any(marker in gender or marker in category for marker in _KIDS_PRODUCT_MARKERS)


def normalize_search_mode(value: str | None) -> str:
    """Normalize hybrid search mode to 'balanced', 'exact', or 'semantic'."""
    if not value:
        return "balanced"
    key = " ".join(value.strip().lower().split())
    return _SEARCH_MODE_ALIASES.get(key, "balanced")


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