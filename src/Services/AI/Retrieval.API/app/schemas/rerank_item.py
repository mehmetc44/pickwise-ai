from pydantic import BaseModel


class RerankItem(BaseModel):
    """TEI /rerank yanıt elemanı."""

    index: int
    score: float

