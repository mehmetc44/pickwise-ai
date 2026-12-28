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


_THOUGHT_BLOCK_RE = re.compile(
    r"<thought>.*?</thought>|<think>.*?</think>|<\|channel>thought.*?<channel\|>",
    re.IGNORECASE | re.DOTALL,
)


def strip_thought_blocks(text: str) -> str:
    """Remove leaked model thinking tags (<thought>, <think>, <|channel>thought)."""
    if not text:
        return ""
    cleaned = _THOUGHT_BLOCK_RE.sub("", text)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def _collect_ids(raw_list: str, ids: list[str], seen: set[str]) -> None:
    for token in raw_list.split(","):
        cleaned = token.strip().strip("\"'`[]()*")
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            ids.append(cleaned)


def extract_product_ids(text: str) -> tuple[str, list[str]]:
    """Strip thought blocks, extract product ID tags, and return (clean_text, unique_ids)."""
    without_thoughts = strip_thought_blocks(text)
    ids: list[str] = []
    seen: set[str] = set()

    for match in _PRODUCT_IDS_BRACKET_RE.finditer(without_thoughts):
        _collect_ids(match.group(1), ids, seen)
    clean_text = _PRODUCT_IDS_BRACKET_RE.sub("", without_thoughts)

    for match in _PRODUCT_IDS_LINE_RE.finditer(clean_text):
        _collect_ids(match.group(1), ids, seen)
    clean_text = _PRODUCT_IDS_LINE_RE.sub("", clean_text)

    # Collapse excessive blank lines left behind after stripping tags
    clean_text = re.sub(r"\n{3,}", "\n\n", clean_text).strip()
    return clean_text, ids
