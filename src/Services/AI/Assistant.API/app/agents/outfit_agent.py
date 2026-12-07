from langgraph.prebuilt import create_react_agent

from app.agents.llm import get_llm
from app.prompts.outfit_prompt import OUTFIT_SYSTEM_PROMPT
from app.tools.search_tools import search_products


def create_outfit_agent():
    """Build the standalone outfit styling ReAct agent powered by the reasoning model."""
    return create_react_agent(
        model=get_llm(model="reasoning"),
        tools=[search_products],
        prompt=OUTFIT_SYSTEM_PROMPT,
    )