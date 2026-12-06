# Assistant.API

LangGraph tabanlı yapay zekâ alışveriş asistanı servisi (boş proje iskeleti).

## Klasör Yapısı

```text
app/
├── main.py          # FastAPI giriş noktası (router bağlantısı)
├── endpoints.py     # HTTP uçları (/, /health — buraya /chat eklenecek)
├── config.py        # .env ayarları
├── schemas/         # Request / Response DTO modelleri
├── agents/          # LangGraph state & node'ları
└── tools/           # Catalog.API ile konuşan ajan araçları
```

## Çalıştırma

```bash
cd src/Services/AI/Assistant.API
uv sync
uv run uvicorn app.main:app --port 8010 --reload
```

