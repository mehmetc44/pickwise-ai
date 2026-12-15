from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    """Incoming user message payload for the assistant."""

    message: str = Field(..., min_length=1, description="User query or message.")
    thread_id: str | None = Field(
        default=None,
        description="Conversation thread ID for multi-turn memory. Auto-generated if omitted.",
    )
    image: str | None = Field(
        default=None,
        description="Optional image URL, local file path, or base64 data URL.",
    )