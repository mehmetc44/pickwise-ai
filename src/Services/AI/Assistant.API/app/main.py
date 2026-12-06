from fastapi import FastAPI

from app.endpoints import router

app = FastAPI(
    title="Assistant.API",
    description="LangGraph Tabanlı AI Alışveriş Asistanı Servisi",
    version="0.1.0",
)

app.include_router(router)

