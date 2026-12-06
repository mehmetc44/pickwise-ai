from langgraph.graph import END, START, StateGraph

from app.graph.nodes import search_agent_node, supervisor_node
from app.graph.state import State


def build_graph():
    """Wire nodes and edges into the compiled LangGraph workflow."""
    builder = StateGraph(State)

    builder.add_node("supervisor", supervisor_node)
    builder.add_node("search_agent", search_agent_node)

    builder.add_edge(START, "supervisor")
    builder.add_conditional_edges(
        "supervisor",
        lambda state: state["next_agent"],
        {
            "search_agent": "search_agent",
            "FINISH": END,
        },
    )
    builder.add_edge("search_agent", END)

    return builder.compile()


assistant_graph = build_graph()