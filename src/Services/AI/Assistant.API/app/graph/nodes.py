import logging
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

from app.agents.outfit_agent import create_outfit_agent
from app.agents.search_agent import create_search_agent
from app.agents.supervisor_agent import SupervisorAgent
from app.agents.vision_agent import VisionAgent
from app.config import settings
from app.graph.state import State
from app.helpers.catalog_colors import get_catalog_colors

logger = logging.getLogger("uvicorn.error")

_supervisor = SupervisorAgent()
_vision_agent = VisionAgent()
_search_agent = create_search_agent()
_outfit_agent = create_outfit_agent()

_TOOL_TO_NODE = {
    "delegate_to_vision": ("vision_agent", "focus"),
    "delegate_to_search": ("search_agent", "query"),
    "delegate_to_outfit": ("outfit_agent", "request"),
}


def _trim_history(messages: list[BaseMessage]) -> list[BaseMessage]:
    """Keep only the most recent N messages to prevent token bloat in multi-turn chats."""
    limit = settings.max_history_messages
    if limit > 0 and len(messages) > limit:
        return list(messages[-limit:])
    return list(messages)


async def _build_worker_messages(state: State) -> list[BaseMessage]:
    """Attach supervisor's enriched task_instruction and live catalog colors for worker agents."""
    messages = _trim_history(state["messages"])
    colors = await get_catalog_colors()

    context_parts = [f"[Katalogdaki Mevcut Renkler]: {', '.join(colors)}"]
    instruction = state.get("task_instruction")
    if instruction:
        context_parts.insert(0, f"[Supervisor Görev Özeti]: {instruction}")

    messages.append(HumanMessage(content="\n".join(context_parts)))
    return messages


async def supervisor_node(state: State) -> dict:
    """Route deterministically to vision_agent for new images, otherwise delegate via SupervisorAgent."""
    if state.get("image"):
        latest_user_text = ""
        for msg in reversed(state["messages"]):
            if isinstance(msg, HumanMessage):
                latest_user_text = str(msg.content).strip()
                break

        focus = (
            f"Kullanıcının isteği: '{latest_user_text}'. "
            "Görselde birden fazla kıyafet/aksesuar varsa YALNIZCA kullanıcının bahsettiği parçaya odaklanarak "
            "türünü, rengini, desenini, kesimini, kumaşını ve stilini analiz et."
            if latest_user_text
            else "Görseldeki ana ürünün türünü, rengini, desenini, kesimini, kumaşını ve stilini analiz et."
        )
        logger.info("Supervisor decision | deterministic route -> vision_agent | focus=%r", focus[:120])
        return {
            "next_agent": "vision_agent",
            "task_instruction": focus,
        }

    ai_message = await _supervisor.route(
        messages=_trim_history(state["messages"]),
        has_new_image=False,
        vision_analysis=state.get("vision_analysis"),
    )

    tool_calls = getattr(ai_message, "tool_calls", None) or []
    logger.info(
        "Supervisor decision | model=%s | tool_calls=%s",
        ai_message.response_metadata.get("model_name"),
        tool_calls,
    )

    if tool_calls:
        call = tool_calls[0]
        target = _TOOL_TO_NODE.get(call["name"])
        if target:
            node_name, arg_key = target
            args = call.get("args") or {}
            return {
                "next_agent": node_name,
                "task_instruction": args.get(arg_key),
            }

    return {
        "next_agent": "FINISH",
        "messages": [AIMessage(content=str(ai_message.content), name="supervisor")],
    }


async def vision_agent_node(state: State) -> dict:
    """Analyze the uploaded image via VLM, store text summary, and clear raw image input."""
    image_source = state.get("image")
    if not image_source:
        return {"vision_analysis": None}

    try:
        analysis = await _vision_agent.analyze(
            image_source=image_source,
            focus=state.get("task_instruction"),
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


async def search_agent_node(state: State) -> dict:
    """Run search agent and append only its final response to graph state."""
    worker_messages = await _build_worker_messages(state)
    result = await _search_agent.ainvoke({"messages": worker_messages})
    final_message = result["messages"][-1]
    return {
        "messages": [AIMessage(content=final_message.content, name="search_agent")],
        "task_instruction": None,
    }


async def outfit_agent_node(state: State) -> dict:
    """Run outfit styling agent and append only its final response to graph state."""
    worker_messages = await _build_worker_messages(state)
    result = await _outfit_agent.ainvoke({"messages": worker_messages})
    final_message = result["messages"][-1]
    return {
        "messages": [AIMessage(content=final_message.content, name="outfit_agent")],
        "task_instruction": None,
    }