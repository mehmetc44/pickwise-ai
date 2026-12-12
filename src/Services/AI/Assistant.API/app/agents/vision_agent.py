from langchain_core.messages import HumanMessage, SystemMessage

from app.agents.llm import get_llm
from app.helpers.image_loader import to_image_data_url
from app.prompts.vision_prompt import VISION_SYSTEM_PROMPT


class VisionAgent:
    """Pure VLM image analysis agent decoupled from LangGraph state."""

    def __init__(self) -> None:
        self._llm = get_llm(model="vision", temperature=0.1, max_tokens=1500)

    async def analyze(self, image_source: str, focus: str | None = None) -> str:
        """Resize the image and produce a structured Turkish fashion/product description."""
        data_url = await to_image_data_url(image_source)
        instruction = (
            f"Odaklanılacak detay: {focus}"
            if focus
            else "Görseldeki ana ürünü tüm stil ve katalog özellikleriyle analiz et."
        )

        messages = [
            SystemMessage(content=VISION_SYSTEM_PROMPT),
            HumanMessage(
                content=[
                    {"type": "text", "text": instruction},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ]
            ),
        ]

        response = await self._llm.ainvoke(messages)
        content = (
            response.content
            if isinstance(response.content, str)
            else str(response.content)
        )

        # Fallback for reasoning VLMs that return text inside reasoning_content
        if not content.strip():
            reasoning = response.additional_kwargs.get(
                "reasoning_content"
            ) or response.additional_kwargs.get("reasoning")
            if reasoning:
                return str(reasoning).strip()

        return content.strip()