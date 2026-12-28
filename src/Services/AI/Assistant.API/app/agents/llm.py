from langchain_openai import ChatOpenAI
from app.config import settings


def get_llm(
    model: str | None = None,
    temperature: float = 0.0,
    max_tokens: int | None = None,
) -> ChatOpenAI:
    """Create a ChatOpenAI client routed through LLMGateway."""
    return ChatOpenAI(
        model=model or settings.default_model,
        # LLMGateway handles provider API keys; SDK only requires a non-empty placeholder
        api_key="llmgateway",
        base_url=settings.llm_gateway_url,
        temperature=temperature,
        max_tokens=max_tokens,
        # Retries and provider fallbacks are owned centrally by LLMGateway
        max_retries=0,
    )
