from typing import Annotated, NotRequired, TypedDict
from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages


class State(TypedDict):
    """Shared graph state accessible and updatable by all graph nodes."""

    # Append-only reducer: preserves existing history instead of overwriting it
    messages: Annotated[list[BaseMessage], add_messages]

    # Optional image input (HTTP URL, local path, or base64 / data URL) kept out of text-only LLM history
    image: NotRequired[str | None]

    # Text summary produced by VisionAgent for the current turn, cleared after ShoppingAgent consumes it
    vision_analysis: NotRequired[str | None]
