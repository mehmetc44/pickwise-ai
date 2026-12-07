from typing import Annotated, NotRequired, TypedDict
from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages


class State(TypedDict):
    """Shared graph state accessible and updatable by all graph nodes."""

    # Append-only reducer: preserves existing history instead of overwriting it
    messages: Annotated[list[BaseMessage], add_messages]

    # Optional image input (HTTP URL, local path, or base64 / data URL) kept out of text-only LLM history
    image: NotRequired[str | None]

    # Text summary produced by VisionAgent so downstream agents understand the uploaded image
    vision_analysis: NotRequired[str | None]

    # Enriched task instruction passed from Supervisor to the selected worker node
    task_instruction: NotRequired[str | None]

    # Routing target selected by the supervisor for the next graph step
    next_agent: NotRequired[str]