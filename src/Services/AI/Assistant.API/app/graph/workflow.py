from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from app.graph.nodes import (
    route_entry,
    shopping_agent_node,
    vision_agent_node,
)
from app.graph.state import State


def build_graph(use_checkpointer: bool = False):
    """Wire deterministic image entry, vision_agent, and central shopping_agent into LangGraph."""
    builder = StateGraph(State)

    builder.add_node("vision_agent", vision_agent_node)
    builder.add_node("shopping_agent", shopping_agent_node)

    builder.add_conditional_edges(
        START,
        route_entry,
        {
            "vision_agent": "vision_agent",
            "shopping_agent": "shopping_agent",
        },
    )
    builder.add_edge("vision_agent", "shopping_agent")
    builder.add_edge("shopping_agent", END)

    checkpointer = MemorySaver() if use_checkpointer else None
    return builder.compile(checkpointer=checkpointer)


# Used by LangGraph Studio (Studio injects its own checkpointer automatically)
assistant_graph = build_graph(use_checkpointer=False)

# Used by FastAPI /chat endpoint for multi-turn conversation memory
chat_graph = build_graph(use_checkpointer=True)
