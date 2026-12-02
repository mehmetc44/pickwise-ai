# Retrieval.API

Bi-Encoder (`Trendyol/TY-ecomm-embed-multilingual-base-v1.2.0`) ve Cross-Encoder (`Trendyol/TY-ecomm-asure-relevance`) modellerini GPU/CPU üzerinde sunan TEI uyumlu AI servisi.

## Klasör Yapısı

```text
app/
├── main.py                        # Uygulama giriş noktası (lifespan + router)
├── endpoints.py                   # HTTP uçları (/embed, /rerank, /health, /info)
├── schemas.py                     # Request / Response DTO modelleri
├── config.py                      # .env ayarları
└── services/
    ├── embedder_service.py        # Bi-Encoder yükleme ve vektör üretimi
    └── reranker_service.py        # Cross-Encoder yükleme ve yeniden sıralama
```

## Uçlar (Endpoints)

### `POST /embed`
```json
{
  "inputs": ["askısız bordo elbise"],
  "normalize": true,
  "truncate": true
}
```
Yanıt: `[[0.0123, -0.0456, ...]]` (768 boyutlu birim vektör listesi)

### `POST /rerank`
```json
{
  "query": "askısız bordo elbise",
  "texts": ["Bordo | Askılı Elbise", "Bordo | Kolsuz Straplez Elbise"],
  "truncate": true
}
```
Yanıt (skora göre azalan sırada):
```json
[
  { "index": 1, "score": 0.9378 },
  { "index": 0, "score": 0.1421 }
]
```

### `GET /health` ve `GET /info`
Servisin model yükleme durumunu, cihazı (`cuda` / `cpu`) ve vektör boyutunu döndürür.
