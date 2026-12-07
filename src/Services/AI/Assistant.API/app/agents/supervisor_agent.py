from langchain_core.messages import AIMessage, BaseMessage, SystemMessage

from app.agents.llm import get_llm
from app.prompts.supervisor_prompt import SUPERVISOR_PROMPT
from app.schemas.handoffs import (
    delegate_to_outfit,
    delegate_to_search,
    delegate_to_vision,
)


class SupervisorAgent:
    """Pure routing agent using tool-calling (bind_tools) decoupled from LangGraph state."""

    def __init__(self) -> None:
        base_llm = get_llm(model="reasoning")
        # Expose delegate_to_vision ONLY when an unanalyzed image is present
        self._llm_with_vision = base_llm.bind_tools(
            [delegate_to_vision, delegate_to_search, delegate_to_outfit]
        )
        self._llm_standard = base_llm.bind_tools(
            [delegate_to_search, delegate_to_outfit]
        )

    async def route(
        self,
        messages: list[BaseMessage],
        has_new_image: bool = False,
        vision_analysis: str | None = None,
    ) -> AIMessage:
        """Evaluate conversation context and return either a worker tool-call or direct reply."""
        system_parts = [SUPERVISOR_PROMPT]

        if has_new_image:
            system_parts.append(
                "\n[GÖRSEL DURUMU]: Kullanıcı bu mesajla birlikte YENİ BİR GÖRSEL yükledi "
                "ve görsel henüz analiz edilmedi. Görseli anlamak için önce `delegate_to_vision` aracını çağır."
            )
        elif vision_analysis:
            system_parts.append(
                f"\n[GÖRSEL ANALİZ SONUCU (VisionAgent)]:\n{vision_analysis}\n"
                "Kullanıcının isteğine göre bu analizi kullanarak `delegate_to_search`, "
                "`delegate_to_outfit` çağır veya sadece görsel hakkında soru sorulduysa doğrudan yanıtla."
            )

        payload = [SystemMessage(content="\n".join(system_parts)), *messages]
        active_llm = self._llm_with_vision if has_new_image else self._llm_standard
        return await active_llm.ainvoke(payload)