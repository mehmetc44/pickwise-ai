from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.endpoints import router

app = FastAPI(
    title="Assistant.API",
    description="LangGraph Tabanlı AI Alışveriş Asistanı Servisi",
    version="0.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router)
