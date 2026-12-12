import re

_PRODUCT_IDS_PATTERN = re.compile(r"\[PRODUCT_IDS:\s*([^\]]+)\]", re.IGNORECASE)


def extract_product_ids(text: str) -> tuple[str, list[str]]:
    """Extract [PRODUCT_IDS: ...] tag from an agent reply and return (clean_text, unique_ids)."""
    ids: list[str] = []
    seen: set[str] = set()

    for match in _PRODUCT_IDS_PATTERN.finditer(text):
        raw_list = match.group(1)
        for token in raw_list.split(","):
            cleaned = token.strip().strip("\"'`")
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                ids.append(cleaned)

    clean_text = _PRODUCT_IDS_PATTERN.sub("", text).strip()
    return clean_text, ids

