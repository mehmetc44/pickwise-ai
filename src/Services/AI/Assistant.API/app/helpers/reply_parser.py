import re

# Matches [PRODUCT_IDS: id1, id2], [PRODUCT_ID: id1], or bare line-level PRODUCT_IDS: id1, id2
# (allowing optional markdown bold/backticks around the label).
_PRODUCT_IDS_BRACKET_RE = re.compile(
    r"\[(?:`|\*\*|\*)?\s*PRODUCT_IDS?\s*(?:`|\*\*|\*)?:\s*([^\]]+)\]",
    re.IGNORECASE,
)
_PRODUCT_IDS_LINE_RE = re.compile(
    r"(?im)^[ \t]*(?:[-*][ \t]*)?(?:`|\*\*|\*)?PRODUCT_IDS?(?:`|\*\*|\*)?:\s*([^\r\n]+)$"
)


def _collect_ids(raw_list: str, ids: list[str], seen: set[str]) -> None:
    for token in raw_list.split(","):
        cleaned = token.strip().strip("\"'`[]()*")
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            ids.append(cleaned)


def extract_product_ids(text: str) -> tuple[str, list[str]]:
    """Extract product ID tags from an agent reply and return (clean_text, unique_ids)."""
    ids: list[str] = []
    seen: set[str] = set()

    for match in _PRODUCT_IDS_BRACKET_RE.finditer(text):
        _collect_ids(match.group(1), ids, seen)
    clean_text = _PRODUCT_IDS_BRACKET_RE.sub("", text)

    for match in _PRODUCT_IDS_LINE_RE.finditer(clean_text):
        _collect_ids(match.group(1), ids, seen)
    clean_text = _PRODUCT_IDS_LINE_RE.sub("", clean_text)

    # Collapse excessive blank lines left behind after stripping tags
    clean_text = re.sub(r"\n{3,}", "\n\n", clean_text).strip()
    return clean_text, ids
