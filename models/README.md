# AI Modelleri (`models/`)

Bu klasör, `Retrieval.API` ve gelecekteki AI servislerinin **çevrimdışı (offline)** olarak kullandığı fiziksel HuggingFace model ağırlıklarını tutar. Büyük boyutlu (`~3.5 GB`) ağırlık dosyaları `.gitignore` ile hariç tutulur; yalnızca bu `README.md` Git'te saklanır.

## Klasör Yapısı ve Aktif Modeller

| Klasör | Aktif Model (HuggingFace Repo ID) | Görevi | Kullanan Servis |
| :--- | :--- | :--- | :--- |
| `embeddings/` | `Trendyol/TY-ecomm-embed-multilingual-base-v1.2.0` *(+ `Alibaba-NLP/new-impl`)* | Türkçe / çok dilli metinleri `768` boyutlu semantik vektöre dönüştürür | [Retrieval.API](file:///home/mehmet/Desktop/AgenticCommerce/src/Services/AI/Retrieval.API/app/services/embedder_service.py) (`POST /embed`) |
| `rerankers/` | `Trendyol/TY-ecomm-asure-relevance` *(opsiyonel yedek: `BAAI/bge-reranker-v2-m3`)* | Sorgu + aday ürün metnini Cross-Encoder ile puanlayıp yeniden sıralar | [Retrieval.API](file:///home/mehmet/Desktop/AgenticCommerce/src/Services/AI/Retrieval.API/app/services/reranker_service.py) (`POST /rerank`) |
| `vision/` *(ileride)* | *Henüz eklenmedi* | Görsel arama / kıyafet embedding modelleri | `Retrieval.API` |

## Docker / Container Kullanımı

Container imajının içine ağır model dosyaları gömülmez (`COPY` yapılmaz); bunun yerine bu klasör salt-okunur volume olarak bağlanır:

```yaml
volumes:
  - ./models:/models:ro
```

