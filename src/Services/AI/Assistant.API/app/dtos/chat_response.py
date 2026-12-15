from pydantic import BaseModel, Field


class ChatResponse(BaseModel):
    """Assistant response returned to the caller."""

    thread_id: str = Field(description="Conversation thread ID for subsequent turns.")
    reply: str = Field(description="Final assistant message.")
    handled_by: str = Field(description="Name of the agent that produced the final reply.")
    product_ids: list[str] = Field(
        default_factory=list,
        description="Catalog product IDs recommended in this turn.",
    )