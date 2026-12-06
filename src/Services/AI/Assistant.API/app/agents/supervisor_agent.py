from langchain_core.messages import AIMessage, BaseMessage, SystemMessage
from pydantic import BaseModel, Field

from app.agents.llm import get_llm
from app.prompts.supervisor_prompt import SUPERVISOR_PROMPT


class delegate_to_search(BaseModel):
    """Katalogda ürün aramak, tavsiye veya hediye önerisi bulmak için uzman Search Agent'a devreder."""

    query: str = Field(
        description="Kullanıcının aradığı ürün veya hediye isteğini özetleyen net Türkçe arama metni."
    )


class SupervisorAgent:
    """Pure routing agent using tool-calling (bind_tools) decoupled from LangGraph state."""

    def __init__(self) -> None:
        self._llm = get_llm(model="fast").bind_tools([delegate_to_search])

    async def route(self, messages: list[BaseMessage]) -> AIMessage:
        """Evaluate conversation history and return either a tool-call handoff or direct reply."""
        payload = [SystemMessage(content=SUPERVISOR_PROMPT), *messages]
        return await self._llm.ainvoke(payload)
