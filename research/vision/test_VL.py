import base64
import mimetypes
import os
import sys
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv
from langchain_core.messages import HumanMessage
from langchain_ollama import ChatOllama
from langchain_openai import ChatOpenAI

# research/vision/.env veya kök .env içindeki OPENROUTER_API_KEY'i yükle
_REPO_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(Path(__file__).resolve().parent / ".env")
load_dotenv(_REPO_ROOT / ".env")

# "openrouter" veya "ollama"
PROVIDER = os.getenv("VL_PROVIDER", "openrouter").lower()

OLLAMA_MODEL = "qwen2.5vl:3b"
OLLAMA_BASE_URL = "http://localhost:11434"

OPENROUTER_MODEL = os.getenv("OPENROUTER_VL_MODEL", "nvidia/nemotron-3.5-super-vl:free")
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")

DEFAULT_IMAGE_PATH = Path(__file__).resolve().parent / "IMG" / "img1.png"

DEFAULT_PROMPT = """Bu görseldeki kıyafeti e-ticaret asistanı gözüyle analiz et.
Aşağıdaki başlıklar altında Türkçe ve kısa cevap ver:
1. Ürün Türü / Kategori
2. Renk ve Desen
3. Yaka Tipi ve Dekolte Durumu
4. Kol Boyu ve Kesim / Kalıp
5. Kısa Stil Özeti
"""


def load_image_base64(image_source: str):
    if image_source.startswith(("http://", "https://")):
        with httpx.Client(timeout=20.0, follow_redirects=True) as client:
            resp = client.get(image_source)
            resp.raise_for_status()
            raw_bytes = resp.content
            mime_type = resp.headers.get(
                "content-type", "image/jpeg"
            ).split(";")[0].strip()
    else:
        path = Path(image_source)
        if not path.exists():
            raise FileNotFoundError(f"Görsel bulunamadı: {path}")

        raw_bytes = path.read_bytes()
        mime_type = mimetypes.guess_type(str(path))[0] or "image/png"

    return base64.b64encode(raw_bytes).decode("utf-8"), mime_type


def _build_llm():
    if PROVIDER == "openrouter":
        api_key = (OPENROUTER_API_KEY or os.getenv("OPENROUTER_API_KEY", "")).strip()
        if not api_key:
            raise ValueError(
                "OPENROUTER_API_KEY bulunamadı! .env içine ekleyin veya "
                "export OPENROUTER_API_KEY='sk-or-...' çalıştırın."
            )
        return ChatOpenAI(
            model=OPENROUTER_MODEL,
            base_url=OPENROUTER_BASE_URL,
            api_key=api_key,
            temperature=0.1,
            max_tokens=1500,
        ), OPENROUTER_MODEL

    return ChatOllama(
        model=OLLAMA_MODEL,
        base_url=OLLAMA_BASE_URL,
        temperature=0.1,
        num_ctx=1024,
        num_predict=128,
        keep_alive="5m",
    ), OLLAMA_MODEL


def analyze_clothing_image(image_source: str, prompt: str = DEFAULT_PROMPT):
    image_start = time.perf_counter()
    b64_image, mime_type = load_image_base64(image_source)
    image_load_time = time.perf_counter() - image_start

    llm, model_name = _build_llm()

    message = HumanMessage(
        content=[
            {"type": "text", "text": prompt},
            {
                "type": "image_url",
                "image_url": f"data:{mime_type};base64,{b64_image}",
            },
        ]
    )

    inference_start = time.perf_counter()
    response = llm.invoke([message])
    inference_time = time.perf_counter() - inference_start

    metadata = response.response_metadata or {}
    content = response.content if isinstance(response.content, str) else str(response.content)
    if not content.strip():
        reasoning = response.additional_kwargs.get("reasoning_content") or response.additional_kwargs.get("reasoning")
        if reasoning:
            content = f"[MODEL SADECE REASONING ÜRETTİ]:\n{reasoning}"

    return (
        content,
        metadata,
        image_load_time,
        inference_time,
        model_name,
    )


def print_metrics(metadata, image_load_time, inference_time):
    print("\n=== PERFORMANS METRİKLERİ ===")

    # Ollama metrikleri varsa yazdır
    duration_fields = [
        "total_duration",
        "load_duration",
        "prompt_eval_duration",
        "eval_duration",
    ]
    if any(k in metadata for k in duration_fields):
        for key in duration_fields:
            value = metadata.get(key)
            if value is not None:
                print(f"{key}: {value / 1e9:.2f} saniye")
        prompt_tokens = metadata.get("prompt_eval_count", 0)
        output_tokens = metadata.get("eval_count", 0)
        eval_duration = metadata.get("eval_duration", 0)
        if eval_duration and output_tokens:
            print(f"Üretim hızı: {output_tokens / (eval_duration / 1e9):.2f} token/sn")
        print(f"Prompt token sayısı: {prompt_tokens}")
        print(f"Üretilen token sayısı: {output_tokens}")
    else:
        # OpenRouter / OpenAI metrikleri
        token_usage = metadata.get("token_usage", {})
        if metadata.get("model_name"):
            print(f"Kullanılan model: {metadata['model_name']}")
        if token_usage:
            print(f"Prompt token: {token_usage.get('prompt_tokens', '-')}")
            print(f"Output token: {token_usage.get('completion_tokens', '-')}")
            print(f"Toplam token: {token_usage.get('total_tokens', '-')}")

    print(f"Görsel yükleme süresi: {image_load_time:.2f} saniye")
    print(f"Python inference süresi: {inference_time:.2f} saniye")


def print_openrouter_quota(api_key: str):
    """OpenRouter /api/v1/key üzerinden hesap kullanım ve ücretsiz kota bilgisini yazdırır."""
    try:
        with httpx.Client(timeout=10.0) as client:
            resp = client.get(
                f"{OPENROUTER_BASE_URL}/key",
                headers={"Authorization": f"Bearer {api_key}"},
            )
            resp.raise_for_status()
            data = resp.json().get("data", {})
            print("\n=== OPENROUTER KOTA / KULLANIM ===")
            print(f"Free Tier: {data.get('is_free_tier')}")
            print(f"Bugünkü Kullanım ($): {data.get('usage_daily', 0)}")
            print(f"Kalan Kredi Limiti: {data.get('limit_remaining', 'Limitsiz (Free tier RPD: 50/gün veya $10+ ise 1000/gün)')}")
            if data.get("rate_limit"):
                print(f"Rate Limit: {data.get('rate_limit')}")
    except Exception as exc:
        print(f"\n⚠️ OpenRouter kota bilgisi alınamadı: {exc}")


if __name__ == "__main__":
    img_source = sys.argv[1] if len(sys.argv) > 1 else str(DEFAULT_IMAGE_PATH)
    prompt_text = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_PROMPT

    print(f"Provider: {PROVIDER}")
    print(f"Görsel: {img_source}\n")

    result, metadata, image_time, inference_time, used_model = analyze_clothing_image(
        img_source, prompt_text
    )

    print(f"Model: {used_model}\n")
    print("=== MODEL ÇIKTISI ===")
    print(result)

    print_metrics(metadata, image_time, inference_time)
    if PROVIDER == "openrouter":
        active_key = (OPENROUTER_API_KEY or os.getenv("OPENROUTER_API_KEY", "")).strip()
        if active_key:
            print_openrouter_quota(active_key)
