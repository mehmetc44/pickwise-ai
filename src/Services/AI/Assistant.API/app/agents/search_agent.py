from langgraph.prebuilt import create_react_agent

from app.agents.llm import get_llm
from app.prompts.search_prompt import SEARCH_SYSTEM_PROMPT
from app.tools.search_tools import get_product_details, search_products


def create_search_agent():
    """Build the standalone search ReAct agent."""
    return create_react_agent(
        model=get_llm(model="reasoning"),
        tools=[search_products, get_product_details],
        prompt=SEARCH_SYSTEM_PROMPT,
    )