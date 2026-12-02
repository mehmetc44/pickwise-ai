from typing import List
from pydantic import BaseModel, Field


class RerankRequest(BaseModel):
    """Cross-Encoder yeniden sıralama istek modeli (HuggingFace TEI ile uyumlu)."""

    query: str = Field(..., min_length=1, description="Kullanıcı arama sorgusu")
    texts: List[str] = Field(..., min_length=1, description="Puanlanacak aday ürün metinleri")
    truncate: bool = Field(default=True, description="Maksimum token sınırını aşan metinlerin kırpılması")

