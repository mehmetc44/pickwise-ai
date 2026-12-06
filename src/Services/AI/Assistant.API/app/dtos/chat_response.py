from pydantic import BaseModel, Field


class ChatResponse(BaseModel):
    """Assistant response returned to the caller."""

    reply: str = Field(description="Final assistant message.")
    handled_by: str = Field(description="Name of the agent that produced the final reply.")