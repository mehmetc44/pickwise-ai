from langgraph.prebuilt import create_react_agent

from app.agents.llm import get_llm
from app.tools.search_tools import get_product_details, search_products


def create_shopping_agent():
    """Build the unified central shopping & styling ReAct agent.

    The dynamic SystemMessage (SHOPPING_SYSTEM_PROMPT + live catalog colors + optional
    current-turn vision analysis) is prepended per turn inside shopping_agent_node so
    the message list ends cleanly on the user's actual HumanMessage.
    """
    return create_react_agent(
        model=get_llm(model="fast"),
        tools=[search_products, get_product_details],
    )
