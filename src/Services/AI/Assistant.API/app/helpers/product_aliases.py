"""Per-turn short alias mapping (P1, P2, ...) so LLMs never handle raw numeric catalog IDs."""

from __future__ import annotations

import contextvars
import re

_ALIAS_RE = re.compile(r"^P(\d+)$", re.IGNORECASE)


class ProductAliasMap:
    """Bidirectional short-code registry scoped to a single agent turn."""

    def __init__(self) -> None:
        self._real_to_alias: dict[str, str] = {}
        self._alias_to_real: dict[str, str] = {}
        self._counter = 0

    def register(self, real_id: str) -> str:
        clean = str(real_id or "").strip()
        if not clean:
            return ""
        if clean in self._real_to_alias:
            return self._real_to_alias[clean]
        self._counter += 1
        alias = f"P{self._counter}"
        self._real_to_alias[clean] = alias
        self._alias_to_real[alias] = clean
        return alias

    def resolve(self, value: str) -> str:
        clean = str(value or "").strip()
        if not clean:
            return ""
        match = _ALIAS_RE.match(clean)
        if match:
            canonical = f"P{match.group(1)}"
            return self._alias_to_real.get(canonical, clean)
        return clean

    def is_known_alias(self, value: str) -> bool:
        match = _ALIAS_RE.match(str(value or "").strip())
        if not match:
            return False
        return f"P{match.group(1)}" in self._alias_to_real


_current_alias_map: contextvars.ContextVar[ProductAliasMap | None] = contextvars.ContextVar(
    "pickwise_product_alias_map",
    default=None,
)


def get_alias_map() -> ProductAliasMap | None:
    return _current_alias_map.get()


def set_alias_map(alias_map: ProductAliasMap) -> contextvars.Token:
    return _current_alias_map.set(alias_map)


def reset_alias_map(token: contextvars.Token) -> None:
    _current_alias_map.reset(token)

