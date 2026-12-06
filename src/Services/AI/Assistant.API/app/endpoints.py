from fastapi import APIRouter
from fastapi.responses import RedirectResponse

router = APIRouter()


@router.get("/", include_in_schema=False)
def root():
    """Doğrudan Swagger UI (/docs) arayüzüne yönlendirir."""
    return RedirectResponse(url="/docs")


@router.get("/health", summary="Sağlık Kontrolü")
def health() -> dict[str, str]:
    return {"status": "ok"}

