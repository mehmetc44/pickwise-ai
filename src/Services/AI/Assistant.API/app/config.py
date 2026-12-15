from pathlib import Path
from dotenv import load_dotenv
from pydantic_settings import BaseSettings, SettingsConfigDict

_BASE_DIR = Path(__file__).resolve().parent.parent

# Export .env variables (e.g. LANGCHAIN_*) to os.environ for LangSmith without overriding Aspire env vars
load_dotenv(_BASE_DIR / ".env", override=False)


class Settings(BaseSettings):
    """Configuration settings for Assistant.API loaded from .env."""

    port: int = 8010
    catalog_api_url: str = "http://localhost:5205"
    llm_gateway_url: str = "http://localhost:5290/v1"
    default_model: str = "fast"

    # Search & reranking limits controlled via configuration, not by the LLM
    search_limit: int = 5
    search_rerank_top_n: int = 20

    model_config = SettingsConfigDict(
        env_file=str(_BASE_DIR / ".env"),
        env_prefix="ASSISTANT_",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    vision_max_image_size: int = 768
    vision_jpeg_quality: int = 85

    # Max number of recent conversation messages sent to LLMs per turn
    max_history_messages: int = 12


settings = Settings()