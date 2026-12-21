"""Configuration and weighted Koton category definitions for catalog-ingestor."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DEFAULT_VARIANTS_CSV = DATA_DIR / "koton_products.csv"
DEFAULT_MODELS_CSV = DATA_DIR / "koton_models.csv"
DEFAULT_EMBEDDINGS_CSV = DATA_DIR / "koton_embeddings.csv"
DEFAULT_SITEMAP_CACHE = DATA_DIR / "sitemap_urls.json"


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables or catalog-ingestor/.env."""

    db_host: str = "localhost"
    db_port: int = 5432
    db_name: str = "catalogdb"
    db_user: str = "postgres"
    db_password: str = "admin123"
    retrieval_api_url: str = "http://localhost:8000"
    embed_batch_size: int = 32

    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_prefix="INGESTOR_",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def db_config(self) -> dict[str, Any]:
        """Return psycopg2 connection kwargs."""
        return {
            "dbname": self.db_name,
            "user": self.db_user,
            "password": self.db_password,
            "host": self.db_host,
            "port": self.db_port,
        }


settings = Settings()

# 118 adult leaf categories on Koton with tiered sampling weights (3x / 2x / 1x)
CATEGORY_WEIGHTS: dict[str, int] = {
    # Tier 1: Core categories (3x — 27 categories)
    "kadin-elbise": 3,
    "kadin-abiye-elbise": 3,
    "kadin-tisort": 3,
    "kadin-bluz": 3,
    "kadin-gomlek": 3,
    "kadin-pantolon": 3,
    "kadin-kot-pantolon": 3,
    "kadin-etek": 3,
    "kadin-kazak-suveter": 3,
    "kadin-sweatshirt": 3,
    "kadin-hirka": 3,
    "kadin-ceket": 3,
    "kadin-blazer-ceket": 3,
    "kadin-mont": 3,
    "kadin-kaban": 3,
    "kadin-trenckot": 3,
    "kadin-ayakkabi": 3,
    "kadin-canta": 3,
    "erkek-tisort": 3,
    "erkek-polo-tisort": 3,
    "erkek-gomlek": 3,
    "erkek-pantolon": 3,
    "erkek-kot-pantolon": 3,
    "erkek-sweatshirt": 3,
    "erkek-kazak-suveter": 3,
    "erkek-mont": 3,
    "erkek-kaban": 3,
    # Tier 2: Secondary categories (2x — 35 categories)
    "kadin-atlet": 2,
    "kadin-bodysuit": 2,
    "kadin-tunik": 2,
    "kadin-kot-etek": 2,
    "kadin-tayt": 2,
    "kadin-esofman-alti": 2,
    "kadin-sort": 2,
    "kadin-kot-sort": 2,
    "kadin-kot-elbise": 2,
    "kadin-tulum": 2,
    "kadin-deri-ceket": 2,
    "kadin-kot-ceket": 2,
    "kadin-yelek": 2,
    "kadin-spor-tisort": 2,
    "kadin-spor-sweatshirt": 2,
    "kadin-spor-tayt": 2,
    "kadin-spor-esofman-alti": 2,
    "kadin-pijama-takim": 2,
    "kadin-bot": 2,
    "kadin-sandalet": 2,
    "kadin-terlik": 2,
    "erkek-hirka": 2,
    "erkek-esofman-alti": 2,
    "erkek-sort-bermuda": 2,
    "erkek-kot-sort": 2,
    "erkek-blazer-ceket": 2,
    "erkek-deri-ceket": 2,
    "erkek-kot-ceket": 2,
    "erkek-trenckot": 2,
    "erkek-yelek": 2,
    "erkek-spor-tisort": 2,
    "erkek-spor-sweatshirt": 2,
    "erkek-spor-esofman-alti": 2,
    "erkek-ayakkabi": 2,
    "erkek-bot": 2,
    # Tier 3: Complementary / niche categories (1x — 56 categories)
    "kadin-bolero": 1,
    "kadin-kimono": 1,
    "kadin-abiye-tulum": 1,
    "kadin-kot-tulum": 1,
    "kadin-parka": 1,
    "kadin-yagmurluk": 1,
    "kadin-panco": 1,
    "kadin-spor-atlet": 1,
    "kadin-spor-sort": 1,
    "kadin-spor-dis-giyim": 1,
    "kadin-sporcu-sutyeni": 1,
    "kadin-sutyen": 1,
    "kadin-kulot": 1,
    "kadin-pijama-ust": 1,
    "kadin-pijama-alt": 1,
    "kadin-gecelik": 1,
    "kadin-sabahlik": 1,
    "kadin-mayo": 1,
    "kadin-bikini-ust": 1,
    "kadin-bikini-alt": 1,
    "kadin-cuzdan": 1,
    "kadin-taki": 1,
    "kadin-kupe": 1,
    "kadin-yuzuk": 1,
    "kadin-saat": 1,
    "kadin-kemer": 1,
    "kadin-gunes-gozlugu": 1,
    "kadin-sapka": 1,
    "kadin-bere": 1,
    "kadin-atki": 1,
    "kadin-eldiven": 1,
    "kadin-sal": 1,
    "kadin-sac-aksesuarlari": 1,
    "kadin-corap": 1,
    "erkek-atlet": 1,
    "erkek-spor-atlet": 1,
    "erkek-spor-sort": 1,
    "erkek-spor-dis-giyim": 1,
    "erkek-boxer": 1,
    "erkek-pijama-takim": 1,
    "erkek-pijama-alt": 1,
    "erkek-deniz-sortu": 1,
    "erkek-terlik": 1,
    "erkek-canta": 1,
    "erkek-cuzdan": 1,
    "erkek-taki": 1,
    "erkek-saat": 1,
    "erkek-kemer": 1,
    "erkek-kravat-papyon": 1,
    "erkek-gunes-gozlugu": 1,
    "erkek-sapka": 1,
    "erkek-bere": 1,
    "erkek-atki": 1,
    "erkek-eldiven": 1,
    "erkek-sal": 1,
    "erkek-corap": 1,
}

