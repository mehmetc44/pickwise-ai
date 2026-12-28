import asyncio
import json
import logging
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage

from app.agents.shopping_agent import create_shopping_agent
from app.agents.vision_agent import VisionAgent
from app.config import settings
from app.graph.state import State
from app.helpers.catalog_categories import get_catalog_categories
from app.helpers.catalog_colors import get_catalog_colors
from app.helpers.product_aliases import ProductAliasMap, reset_alias_map, set_alias_map
from app.helpers.reply_parser import extract_product_ids, strip_thought_blocks
from app.prompts.shopping_prompt import SHOPPING_SYSTEM_PROMPT

logger = logging.getLogger("uvicorn.error")

_vision_agent = VisionAgent()
_shopping_agent = create_shopping_agent()


def _trim_history(messages: list[BaseMessage]) -> list[BaseMessage]:
    """Keep only the most recent N messages to prevent token bloat in multi-turn chats."""
    limit = settings.max_history_messages
    if limit > 0 and len(messages) > limit:
        return list(messages[-limit:])
    return list(messages)


def _format_shown_products_note(shown: list[dict], alias_map: ProductAliasMap) -> str:
    lines: list[str] = []
    for item in shown:
        if not isinstance(item, dict):
            continue
        raw_id = str(item.get("id") or "").strip()
        if not raw_id:
            continue
        alias = alias_map.register(raw_id)
        parts = [alias] + [
            str(item[k]).strip()
            for k in ("name", "gender", "category", "color")
            if item.get(k) not in (None, "", [])
        ]
        if item.get("price") not in (None, ""):
            parts.append(f"{item['price']} TL")
        if item.get("fabric") not in (None, ""):
            parts.append(str(item["fabric"]).strip())
        if parts:
            lines.append("- " + " | ".join(parts))
    return "[Gösterilen ürünler:\n" + "\n".join(lines) + "\n]" if lines else ""


def _format_history_messages(messages: list[BaseMessage], alias_map: ProductAliasMap) -> list[BaseMessage]:
    """Inject aliased shown-product metadata into copied AIMessages without mutating stored checkpoints."""
    formatted: list[BaseMessage] = []
    for msg in _trim_history(messages):
        if isinstance(msg, AIMessage):
            clean_content, _ = extract_product_ids(str(msg.content or ""))
            shown = (msg.additional_kwargs or {}).get("shown_products")
            if isinstance(shown, list) and shown:
                note = _format_shown_products_note(shown, alias_map)
                if note:
                    content = f"{clean_content}\n{note}" if clean_content else note
                    formatted.append(AIMessage(content=content, name=msg.name))
                    continue
            formatted.append(AIMessage(content=clean_content, name=msg.name))
            continue
        formatted.append(msg)
    return formatted


def _build_vision_focus(messages: list[BaseMessage]) -> str:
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


async def _build_shopping_messages(state: State, alias_map: ProductAliasMap) -> list[BaseMessage]:
    """Prepend a single SystemMessage with live catalog metadata and attach vision analysis to the active user turn."""
    colors, categories = await asyncio.gather(
        get_catalog_colors(),
        get_catalog_categories(),
    )
    system_parts = [
        SHOPPING_SYSTEM_PROMPT,
        f"Renkler: {', '.join(colors)}",
        f"Kategoriler: {', '.join(categories)}",
    ]
    history = _format_history_messages(state["messages"], alias_map)

    vision_analysis = state.get("vision_analysis")
    if vision_analysis:
        vision_block = f"[Kullanıcının bu mesajla yüklediği görselin analizi:\n{vision_analysis}\n]"
        attached = False
        for idx in range(len(history) - 1, -1, -1):
            msg = history[idx]
            if isinstance(msg, HumanMessage):
                base_text = str(msg.content).strip()
                new_content = f"{base_text}\n\n{vision_block}" if base_text else vision_block
                history[idx] = HumanMessage(content=new_content, name=msg.name)
                attached = True
                break
        if not attached:
            history.append(HumanMessage(content=vision_block))

    system_msg = SystemMessage(content="\n\n".join(system_parts))
    return [system_msg, *history]


def _compact_entry(data: dict) -> dict:
    return {k: v for k, v in data.items() if v not in (None, "", [], {})}


def _extract_tool_products(
    result_messages: list[BaseMessage],
    alias_map: ProductAliasMap,
) -> tuple[dict[str, dict], bool]:
    """Collect grounded products keyed by REAL catalog ID from this turn's tool outputs."""
    by_id: dict[str, dict] = {}
    has_search = False

    for msg in result_messages:
        if not isinstance(msg, ToolMessage):
            continue
        raw = msg.content
        if isinstance(raw, str):
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                continue
        else:
            data = raw
        if not isinstance(data, dict):
            continue

        if isinstance(data.get("products"), list):
            for p in data["products"]:
                if not isinstance(p, dict) or not (raw_pid := str(p.get("id") or "").strip()):
                    continue
                pid = alias_map.resolve(raw_pid)
                has_search = True
                by_id[pid] = _compact_entry({
                    "id": pid,
                    "name": str(p.get("name") or "").strip(),
                    "gender": p.get("gender"),
                    "category": p.get("category"),
                    "color": p.get("color"),
                    "price": p.get("price"),
                    "fabric": p.get("fabric"),
                })
        elif data.get("found") and isinstance(data.get("product"), dict):
            prod = data["product"]
            base = {
                "name": str(prod.get("name") or "").strip(),
                "gender": prod.get("gender"),
                "category": prod.get("category"),
                "fabric": prod.get("fabric"),
            }
            for var in prod.get("variants") or []:
                if not isinstance(var, dict) or str(var.get("availability") or "").strip().lower() == "outofstock":
                    continue
                if raw_pid := str(var.get("productId") or "").strip():
                    pid = alias_map.resolve(raw_pid)
                    by_id[pid] = _compact_entry({"id": pid, **base, "color": var.get("color"), "price": var.get("price")})

    return by_id, has_search


def _collect_history_product_ids(messages: list[BaseMessage]) -> set[str]:
    ids: set[str] = set()
    for msg in messages:
        if isinstance(msg, AIMessage) and msg.content:
            _, found = extract_product_ids(str(msg.content))
            ids.update(found)
    return ids


def _collect_history_shown_products(messages: list[BaseMessage]) -> dict[str, dict]:
    by_id: dict[str, dict] = {}
    for msg in messages:
        if not isinstance(msg, AIMessage):
            continue
        for item in (msg.additional_kwargs or {}).get("shown_products") or []:
            if isinstance(item, dict):
                pid = str(item.get("id") or "").strip()
                if pid:
                    by_id[pid] = item
    return by_id


def _filter_valid_product_ids(
    raw_text: str,
    tool_products: dict[str, dict],
    has_search: bool,
    history_ids: set[str],
    alias_map: ProductAliasMap,
) -> tuple[str, list[str]]:
    """Resolve short aliases (P1, P2, ...) to real IDs and keep only valid ones."""
    clean_text, explicit_tokens = extract_product_ids(raw_text)
    if not explicit_tokens:
        return raw_text, []

    valid_ids = set(tool_products) if has_search else (set(tool_products) | history_ids)
    kept: list[str] = []
    seen: set[str] = set()
    dropped: list[str] = []
    for tok in explicit_tokens:
        real_id = alias_map.resolve(tok)
        if real_id in valid_ids:
            if real_id not in seen:
                seen.add(real_id)
                kept.append(real_id)
        else:
            dropped.append(tok)

    if dropped:
        logger.warning("ShoppingAgent stripped invalid/stale product_ids=%s | valid=%s", dropped, sorted(valid_ids))
    return (f"{clean_text}\n[PRODUCT_IDS: {', '.join(kept)}]", kept) if kept else (clean_text, [])


async def vision_agent_node(state: State) -> dict:
    """Analyze the uploaded image via VLM, store text summary, and clear raw image input."""
    image_source = state.get("image")
    if not image_source:
        return {"vision_analysis": None}
    try:
        analysis = await _vision_agent.analyze(image_source=image_source, focus=_build_vision_focus(state["messages"]))
        logger.info("VisionAgent analysis | len=%d | preview=%r", len(analysis), analysis[:160])
        return {"vision_analysis": analysis, "image": None}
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
    """Run the central shopping & styling agent with turn-scoped short product aliases (P1, P2, ...)."""
    alias_map = ProductAliasMap()
    token = set_alias_map(alias_map)
    try:
        shopping_messages = await _build_shopping_messages(state, alias_map)
        history_ids = _collect_history_product_ids(state["messages"])
        history_shown = _collect_history_shown_products(state["messages"])

        result = await _shopping_agent.ainvoke({"messages": shopping_messages})
        result_messages: list[BaseMessage] = result["messages"]
        final_message = result_messages[-1]
        model_name = (getattr(final_message, "response_metadata", None) or {}).get("model_name")
        raw_text = strip_thought_blocks(str(final_message.content or ""))
        tool_products, has_search = _extract_tool_products(result_messages, alias_map)
        tool_calls = [
            (str(tc.get("name")), tc.get("args"))
            for msg in result_messages if isinstance(msg, AIMessage)
            for tc in (getattr(msg, "tool_calls", None) or [])
        ]

        final_text, kept_ids = _filter_valid_product_ids(raw_text, tool_products, has_search, history_ids, alias_map)
        shown_products = [meta for pid in kept_ids if (meta := tool_products.get(pid) or history_shown.get(pid))]

        logger.info(
            "ShoppingAgent completed | model=%s | tool_calls=%s | tool_products=%d | final_ids=%s | reply_preview=%r",
            model_name, tool_calls, len(tool_products), kept_ids, raw_text[:140],
        )
        ai_msg = AIMessage(
            content=final_text,
            name="shopping_agent",
            additional_kwargs={"shown_products": shown_products} if shown_products else {},
        )
        return {"messages": [ai_msg], "vision_analysis": None}
    finally:
        reset_alias_map(token)
