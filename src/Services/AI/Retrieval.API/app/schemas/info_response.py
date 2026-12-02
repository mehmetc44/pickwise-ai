from typing import Optional
from pydantic import BaseModel


class InfoResponse(BaseModel):
    embed_model_id: str
    rerank_model_id: str
    dimension: Optional[int]
    device: str
    embed_device: Optional[str]
    rerank_device: Optional[str]
    embed_dtype: str
    max_seq_length: Optional[int]
    max_batch: int
    gpu: Optional[str]

