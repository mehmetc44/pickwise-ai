from typing import Annotated, TypedDict
from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages


class State(TypedDict):
    """Shared graph state accessible and updatable by all agents."""

    # Append-only reducer: preserves existing history instead of overwriting it
    messages: Annotated[list[BaseMessage], add_messages]
    next_agent: str