import logging
from uuid import uuid4

from fastapi import APIRouter
from fastapi.responses import RedirectResponse
from langchain_core.messages import HumanMessage

from app.dtos.chat_request import ChatRequest
from app.dtos.chat_response import ChatResponse
from app.graph.workflow import chat_graph
from app.helpers.reply_parser import extract_product_ids

logger = logging.getLogger("uvicorn.error")

router = APIRouter()


@router.get("/", include_in_schema=False)
def root():
    """Redirect root requests directly to Swagger UI (/docs)."""
    return RedirectResponse(url="/docs")


@router.get("/health", summary="Health Check")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.post("/chat", response_model=ChatResponse, summary="Chat with the AI Assistant")
async def chat(request: ChatRequest) -> ChatResponse:
    """Invoke the checkpointed LangGraph workflow with multi-turn thread memory."""
    thread_id = (request.thread_id or "").strip() or str(uuid4())
    logger.info(
        "POST /chat | thread_id=%s | message=%r | has_image=%s | image_len=%d",
        thread_id,
        request.message[:80],
        bool(request.image),
        len(request.image) if request.image else 0,
    )

    try:
        result = await chat_graph.ainvoke(
            {
                "messages": [HumanMessage(content=request.message)],
                "image": request.image,
            },
            config={"configurable": {"thread_id": thread_id}},
        )
        final_message = result["messages"][-1]
        clean_reply, product_ids = extract_product_ids(str(final_message.content))
        handled_by = final_message.name or "assistant"

        logger.info(
            "POST /chat done | thread_id=%s | handled_by=%s | product_ids_count=%d | product_ids=%s",
            thread_id,
            handled_by,
            len(product_ids),
            product_ids,
        )

        return ChatResponse(
            thread_id=thread_id,
            reply=clean_reply,
            handled_by=handled_by,
            product_ids=product_ids,
        )
    except Exception as exc:
        logger.exception("POST /chat failed | thread_id=%s | error=%s", thread_id, exc)
        return ChatResponse(
            thread_id=thread_id,
            reply="Üzgünüm, şu an yapay zeka servisinde geçici bir sorun oluştu. Lütfen birkaç saniye sonra tekrar dener misin?",
            handled_by="system",
            product_ids=[],
        )