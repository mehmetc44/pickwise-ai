from fastapi import APIRouter
from fastapi.responses import RedirectResponse
from langchain_core.messages import HumanMessage

from app.dtos.chat_request import ChatRequest
from app.dtos.chat_response import ChatResponse
from app.graph.workflow import assistant_graph
from app.helpers.reply_parser import extract_product_ids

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
    """Invoke the LangGraph workflow for a single user turn."""
    result = await assistant_graph.ainvoke(
        {
            "messages": [HumanMessage(content=request.message)],
            "image": request.image,
        }
    )
    final_message = result["messages"][-1]
    clean_reply, product_ids = extract_product_ids(str(final_message.content))

    return ChatResponse(
        reply=clean_reply,
        handled_by=final_message.name or "assistant",
        product_ids=product_ids,
    )