import asyncio
import json
import logging
import re
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage

from app.agents.shopping_agent import create_shopping_agent
from app.agents.vision_agent import VisionAgent
from app.config import settings
from app.graph.state import State
from app.helpers.catalog_categories import get_catalog_categories
from app.helpers.catalog_colors import get_catalog_colors
from app.helpers.reply_parser import extract_product_ids
from app.prompts.shopping_prompt import SHOPPING_SYSTEM_PROMPT

logger = logging.getLogger("uvicorn.error")

_vision_agent = VisionAgent()
_shopping_agent = create_shopping_agent()

_NEGATIVE_REPLY_MARKERS = (
    "uygun ürün bulun",
    "ürün bulunamadı",
    "ürün bulamadım",
    "sonuç bulunamadı",
    "stokta yok",
    "stokta bulunmuyor",
    "stokta kalmadı",
    "tükendi",
    "kalmadı",
    "mevcut değil",
    "katalogda bulunamadı",
)
_WORD_RE = re.compile(r"[a-zçğıöşü0-9]+", re.IGNORECASE)
_STOP_WORDS = {"ve", "ile", "için", "bir", "bu", "renk", "renkli", "ürün", "koton", "uzun", "kısa", "kollu"}


def _trim_history(messages: list[BaseMessage]) -> list[BaseMessage]:
    """Keep only the most recent N messages to prevent token bloat in multi-turn chats."""
    limit = settings.max_history_messages
    if limit > 0 and len(messages) > limit:
        return list(messages[-limit:])
    return list(messages)


def _build_vision_focus(messages: list[BaseMessage]) -> str:
    """Build a focused analysis prompt from the latest user message."""
    latest_user_text = ""
    for msg in reversed(messages):
        if isinstance(msg, HumanMessage):
            latest_user_text = str(msg.content).strip()
            break

    if latest_user_text:
        return (
            f"Kullanıcının isteği: '{latest_user_text}'. "
            "Görselde birden fazla kıyafet/aksesuar varsa YALNIZCA kullanıcının bahsettiği parçaya odaklanarak "
            "türünü, rengini, desenini, kesimini, kumaşını ve stilini analiz et."
        )
    return "Görseldeki ana ürünün türünü, rengini, desenini, kesimini, kumaşını ve stilini analiz et."


def route_entry(state: State) -> str:
    """Deterministically route image turns to vision_agent and text turns straight to shopping_agent."""
    return "vision_agent" if state.get("image") else "shopping_agent"


async def _build_shopping_messages(state: State) -> list[BaseMessage]:
    """Prepend a single SystemMessage with live catalog colors, categories, and optional vision analysis."""
    colors, categories = await asyncio.gather(
        get_catalog_colors(),
        get_catalog_categories(),
    )
    system_parts = [
        SHOPPING_SYSTEM_PROMPT,
        f"Renkler: {', '.join(colors)}",
        f"Kategoriler: {', '.join(categories)}",
    ]
    vision_analysis = state.get("vision_analysis")
    if vision_analysis:
        system_parts.append(f"Görsel analizi:\n{vision_analysis}")

    system_msg = SystemMessage(content="\n\n".join(system_parts))
    return [system_msg, *_trim_history(state["messages"])]


def _extract_tool_products(
    result_messages: list[BaseMessage],
) -> tuple[list[dict[str, str]], list[list[dict[str, str]]]]:
    """Collect flat grounded products and per-search_products-call groups from this turn."""
    collected: list[dict[str, str]] = []
    search_groups: list[list[dict[str, str]]] = []
    seen_ids: set[str] = set()

    for msg in result_messages:
        if not isinstance(msg, ToolMessage):
            continue
        raw_content = msg.content
        if isinstance(raw_content, str):
            try:
                data = json.loads(raw_content)
            except json.JSONDecodeError:
                continue
        elif isinstance(raw_content, dict):
            data = raw_content
        else:
            continue

        if not isinstance(data, dict):
            continue

        products = data.get("products")
        if isinstance(products, list):
            group: list[dict[str, str]] = []
            for p in products:
                if not isinstance(p, dict):
                    continue
                pid = str(p.get("id") or "").strip()
                if not pid:
                    continue
                entry = {"id": pid, "name": str(p.get("name") or "").strip(), "source": "search"}
                group.append(entry)
                if pid not in seen_ids:
                    seen_ids.add(pid)
                    collected.append(entry)
            if group:
                search_groups.append(group)
            continue

        if data.get("found") and isinstance(data.get("product"), dict):
            prod = data["product"]
            pname = str(prod.get("name") or "").strip()
            for var in prod.get("variants") or []:
                if not isinstance(var, dict):
                    continue
                avail = str(var.get("availability") or "").strip().lower()
                if avail and avail == "outofstock":
                    continue
                pid = str(var.get("productId") or "").strip()
                if pid and pid not in seen_ids:
                    seen_ids.add(pid)
                    collected.append({"id": pid, "name": pname, "source": "details"})

    return collected, search_groups


def _match_products_by_name(lower_text: str, tool_products: list[dict[str, str]]) -> list[str]:
    matched: list[str] = []
    for p in tool_products:
        tokens = [
            tok for tok in _WORD_RE.findall(p["name"].lower())
            if len(tok) >= 4 and tok not in _STOP_WORDS
        ]
        if not tokens:
            continue
        hits = sum(1 for tok in set(tokens) if tok in lower_text)
        needed = 2 if len(set(tokens)) >= 2 else 1
        if hits >= needed:
            matched.append(p["id"])
    return matched[:4]


def _collect_history_product_ids(messages: list[BaseMessage]) -> set[str]:
    """Collect valid product IDs previously mentioned in assistant history."""
    ids: set[str] = set()
    for msg in messages:
        if isinstance(msg, AIMessage) and msg.content:
            _, found = extract_product_ids(str(msg.content))
            ids.update(found)
    return ids


def _fill_missing_search_groups(
    kept: list[str],
    lower_text: str,
    search_groups: list[list[dict[str, str]]],
    max_total: int = 4,
) -> list[str]:
    """Recover one matching product from each search_products group not yet represented in kept."""
    if not search_groups or any(marker in lower_text for marker in _NEGATIVE_REPLY_MARKERS):
        return kept

    kept_set = set(kept)
    updated = list(kept)
    for group in search_groups:
        if len(updated) >= max_total:
            break
        group_ids = {p["id"] for p in group}
        if kept_set & group_ids:
            continue
        matched = _match_products_by_name(lower_text, group)
        candidate = matched[0] if matched else group[0]["id"]
        if candidate not in kept_set:
            updated.append(candidate)
            kept_set.add(candidate)
    return updated


def _ensure_grounded_product_ids(
    final_text: str,
    tool_products: list[dict[str, str]],
    history_ids: set[str] | None = None,
    search_groups: list[list[dict[str, str]]] | None = None,
) -> str:
    """Validate emitted [PRODUCT_IDS: ...] against turn-scoped tool IDs and recover if missing."""
    clean_text, explicit_ids = extract_product_ids(final_text)
    if not tool_products:
        return final_text

    has_search = any(p["source"] == "search" for p in tool_products)
    # When new search_products calls ran this turn, NEVER allow stale IDs from previous turns.
    valid_ids = (
        {p["id"] for p in tool_products}
        if has_search
        else ({p["id"] for p in tool_products} | (history_ids or set()))
    )
    groups = search_groups or []

    if explicit_ids:
        kept = [pid for pid in explicit_ids if pid in valid_ids]
        dropped = [pid for pid in explicit_ids if pid not in valid_ids]
        if not dropped:
            return final_text
        logger.warning(
            "ShoppingAgent stripped stale/hallucinated product_ids=%s | valid=%s",
            dropped,
            sorted(valid_ids),
        )
        if kept:
            kept = _fill_missing_search_groups(kept, clean_text.lower(), groups)
            return f"{clean_text}\n[PRODUCT_IDS: {', '.join(kept)}]"
        # All emitted IDs were stale/hallucinated — fall through to grounded recovery on clean_text
        final_text = clean_text

    lower_text = final_text.lower()

    # 1) Explicit mention of returned IDs in prose
    mentioned_ids = [p["id"] for p in tool_products if p["id"] in final_text]
    if mentioned_ids:
        recovered = _fill_missing_search_groups(mentioned_ids[:4], lower_text, groups)
        return f"{final_text}\n[PRODUCT_IDS: {', '.join(recovered)}]"

    # 2) Distinctive product-name matches in prose
    name_matched = _match_products_by_name(lower_text, tool_products)
    if name_matched:
        recovered = _fill_missing_search_groups(name_matched, lower_text, groups)
        return f"{final_text}\n[PRODUCT_IDS: {', '.join(recovered)}]"

    # 3) Negative / out-of-stock / no-match responses must NOT attach cards
    if any(marker in lower_text for marker in _NEGATIVE_REPLY_MARKERS):
        return final_text

    # 4) Fallback: one item per search group (for multi-call outfit turns) or top 3 search results
    if len(groups) >= 2:
        per_group = _fill_missing_search_groups([], lower_text, groups)
        if per_group:
            return f"{final_text}\n[PRODUCT_IDS: {', '.join(per_group)}]"

    search_ids = [p["id"] for p in tool_products if p["source"] == "search"][:3]
    if search_ids:
        return f"{final_text}\n[PRODUCT_IDS: {', '.join(search_ids)}]"

    return final_text


async def vision_agent_node(state: State) -> dict:
    """Analyze the uploaded image via VLM, store text summary, and clear raw image input."""
    image_source = state.get("image")
    if not image_source:
        return {"vision_analysis": None}

    focus = _build_vision_focus(state["messages"])
    try:
        analysis = await _vision_agent.analyze(
            image_source=image_source,
            focus=focus,
        )
        logger.info("VisionAgent analysis | len=%d | preview=%r", len(analysis), analysis[:160])
        return {
            "vision_analysis": analysis,
            "image": None,
        }
    except Exception as exc:
        logger.exception("VisionAgent failed: %s", exc)
        return {
            "vision_analysis": (
                "[GÖRSEL ANALİZ HATASI]: Görsel analiz servisi şu an yanıt veremedi. "
                "Kullanıcıya görselin geçici bir sorun nedeniyle incelenemediğini ve ürününü kısaca yazarak arayabileceğini nazikçe bildir."
            ),
            "image": None,
        }


async def shopping_agent_node(state: State) -> dict:
    """Run the central shopping & styling agent and clear consumed vision_analysis."""
    shopping_messages = await _build_shopping_messages(state)
    history_ids = _collect_history_product_ids(state["messages"])
    result = await _shopping_agent.ainvoke({"messages": shopping_messages})
    result_messages: list[BaseMessage] = result["messages"]
    final_message = result_messages[-1]

    model_name = (getattr(final_message, "response_metadata", None) or {}).get("model_name")
    raw_text = str(final_message.content or "").strip()
    if not raw_text:
        extra = getattr(final_message, "additional_kwargs", None) or {}
        has_reasoning = bool(extra.get("reasoning_content") or extra.get("reasoning"))
        logger.warning(
            "ShoppingAgent empty final reply | model=%s | has_reasoning=%s",
            model_name,
            has_reasoning,
        )

    tool_products, search_groups = _extract_tool_products(result_messages)
    tool_calls_detail = [
        (str(tc.get("name")), tc.get("args"))
        for msg in result_messages
        if isinstance(msg, AIMessage)
        for tc in (getattr(msg, "tool_calls", None) or [])
    ]

    _, raw_ids = extract_product_ids(raw_text)
    final_text = _ensure_grounded_product_ids(
        raw_text,
        tool_products,
        history_ids=history_ids,
        search_groups=search_groups,
    )
    _, extracted_ids = extract_product_ids(final_text)

    logger.info(
        "ShoppingAgent completed | model=%s | tool_calls=%s | tool_products=%d | raw_ids=%s | final_ids=%s | reply_preview=%r",
        model_name,
        tool_calls_detail,
        len(tool_products),
        raw_ids,
        extracted_ids,
        raw_text[:140],
    )

    return {
        "messages": [AIMessage(content=final_text, name="shopping_agent")],
        "vision_analysis": None,
    }
