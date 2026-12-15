from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from app.graph.nodes import (
    outfit_agent_node,
    search_agent_node,
    supervisor_node,
    vision_agent_node,
)
from app.graph.state import State


def build_graph(use_checkpointer: bool = False):
    """Wire supervisor, vision, search, and outfit nodes into the LangGraph workflow."""
    builder = StateGraph(State)

    builder.add_node("supervisor", supervisor_node)
    builder.add_node("vision_agent", vision_agent_node)
    builder.add_node("search_agent", search_agent_node)
    builder.add_node("outfit_agent", outfit_agent_node)

    builder.add_edge(START, "supervisor")
    builder.add_conditional_edges(
        "supervisor",
        lambda state: state["next_agent"],
        {
            "vision_agent": "vision_agent",
            "search_agent": "search_agent",
            "outfit_agent": "outfit_agent",
            "FINISH": END,
        },
    )

    # Vision returns to supervisor so it can chain into search, outfit, or direct answer
    builder.add_edge("vision_agent", "supervisor")
    builder.add_edge("search_agent", END)
    builder.add_edge("outfit_agent", END)

    checkpointer = MemorySaver() if use_checkpointer else None
    return builder.compile(checkpointer=checkpointer)


# Used by LangGraph Studio (Studio injects its own checkpointer automatically)
assistant_graph = build_graph(use_checkpointer=False)

# Used by FastAPI /chat endpoint for multi-turn conversation memory
chat_graph = build_graph(use_checkpointer=True)