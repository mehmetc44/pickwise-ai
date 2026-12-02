from typing import List, Union
from pydantic import BaseModel, Field


class EmbedRequest(BaseModel):
    """Vektör üretim istek modeli (HuggingFace TEI ile uyumlu)."""

    inputs: Union[str, List[str]] = Field(
        ...,
        description="Vektöre dönüştürülecek tek metin veya metin listesi",
        examples=[["siyah keten gömlek", "askısız bordo elbise"]],
    )
    normalize: bool = Field(
        default=True,
        description="Vektörün L2 normalizasyonu yapılıp birim vektöre dönüştürülmesi",
    )
    truncate: bool = Field(
        default=True,
        description="Maksimum token sınırını aşan metinlerin kırpılması",
    )

