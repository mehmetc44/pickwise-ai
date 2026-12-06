from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    """Incoming user message payload for the assistant."""

    message: str = Field(..., min_length=1, description="User query or message.")

