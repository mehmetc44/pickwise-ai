import logging
from langchain_core.messages import AIMessage

from app.agents.search_agent import create_search_agent
from app.agents.supervisor_agent import SupervisorAgent
from app.graph.state import State

logger = logging.getLogger("uvicorn.error")

_supervisor = SupervisorAgent()
_search_agent = create_search_agent()


async def supervisor_node(state: State) -> dict:
    """Route via tool call to search_agent, or finish with supervisor's direct reply."""
    ai_message = await _supervisor.route(state["messages"])
    logger.info(
        "Supervisor decision | model=%s | tool_calls=%s",
        ai_message.response_metadata.get("model_name"),
        getattr(ai_message, "tool_calls", None),
    )

    if getattr(ai_message, "tool_calls", None):
        return {"next_agent": "search_agent"}

    return {
        "next_agent": "FINISH",
        "messages": [AIMessage(content=str(ai_message.content), name="supervisor")],
    }


async def search_agent_node(state: State) -> dict:
    """Run search agent and append only its final response to graph state."""
    result = await _search_agent.ainvoke({"messages": state["messages"]})
    final_message = result["messages"][-1]

    return {
        "messages": [
            AIMessage(content=final_message.content, name="search_agent")
        ]
    }
