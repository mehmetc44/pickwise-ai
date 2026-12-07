import logging
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

from app.agents.outfit_agent import create_outfit_agent
from app.agents.search_agent import create_search_agent
from app.agents.supervisor_agent import SupervisorAgent
from app.agents.vision_agent import VisionAgent
from app.graph.state import State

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


def _build_worker_messages(state: State) -> list[BaseMessage]:
    """Attach supervisor's enriched task_instruction when delegating to a worker."""
    messages = list(state["messages"])
    instruction = state.get("task_instruction")
    if instruction:
        messages.append(
            HumanMessage(content=f"[Supervisor Görev Özeti]: {instruction}")
        )
    return messages


async def supervisor_node(state: State) -> dict:
    """Route via tool call to vision/search/outfit, or finish with direct reply."""
    has_new_image = bool(state.get("image"))
    ai_message = await _supervisor.route(
        messages=state["messages"],
        has_new_image=has_new_image,
        vision_analysis=state.get("vision_analysis"),
    )

    tool_calls = getattr(ai_message, "tool_calls", None) or []
    logger.info(
        "Supervisor decision | model=%s | has_new_image=%s | tool_calls=%s",
        ai_message.response_metadata.get("model_name"),
        has_new_image,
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

    analysis = await _vision_agent.analyze(
        image_source=image_source,
        focus=state.get("task_instruction"),
    )
    return {
        "vision_analysis": analysis,
        "image": None,
    }


async def search_agent_node(state: State) -> dict:
    """Run search agent and append only its final response to graph state."""
    result = await _search_agent.ainvoke({"messages": _build_worker_messages(state)})
    final_message = result["messages"][-1]
    return {
        "messages": [AIMessage(content=final_message.content, name="search_agent")],
        "task_instruction": None,
    }


async def outfit_agent_node(state: State) -> dict:
    """Run outfit styling agent and append only its final response to graph state."""
    result = await _outfit_agent.ainvoke({"messages": _build_worker_messages(state)})
    final_message = result["messages"][-1]
    return {
        "messages": [AIMessage(content=final_message.content, name="outfit_agent")],
        "task_instruction": None,
    }