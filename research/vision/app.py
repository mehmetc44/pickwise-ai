"""Vision-Language (VLM) Lab — Görsel Analiz Arayüzü (Streamlit + OpenRouter / NVIDIA NIM)."""

from __future__ import annotations

import base64
import os
import time
from io import BytesIO
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv
from langchain_core.messages import HumanMessage
from langchain_openai import ChatOpenAI
from PIL import Image, ImageOps

_VISION_DIR = Path(__file__).resolve().parent
load_dotenv(_VISION_DIR / ".env", override=True)

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1"

VLM_MODEL_LABELS = {
    "openrouter::google/gemma-4-26b-a4b-it": "OpenRouter · google/gemma-4-26b-a4b-it (26B / 3.8B aktif MoE)",
    "nvidia::nvidia/nemotron-3.5-super-vl-120b-a12b": "NVIDIA · nvidia/nemotron-3.5-super-vl-120b-a12b (120B / 12B aktif MoE)",
    "nvidia::z-ai/glm-5.3-flash": "NVIDIA · z-ai/glm-5.3-flash (320B / 18B aktif MoE)",
    "nvidia::stepfun-ai/step-5-preview": "NVIDIA · stepfun-ai/step-5-preview (~600B / 27B aktif MoE)",
    "nvidia::thinkingmachines/inkling-2-small": "NVIDIA · thinkingmachines/inkling-2-small (MoE)",
    "nvidia::nvidia/nemotron-3-nano-omni-30b-a3b-reasoning": "NVIDIA · nvidia/nemotron-3-nano-omni-30b-a3b-reasoning (30B / 3B aktif MoE)",
}
VLM_MODELS = list(VLM_MODEL_LABELS.keys())
DEFAULT_MODEL_KEY = VLM_MODELS[0]
FALLBACK_MODEL_KEY = "openrouter::google/gemma-4-26b-a4b-it"

DEFAULT_PROMPT = """Bu görseldeki kıyafeti e-ticaret asistanı gözüyle analiz et.
Aşağıdaki başlıklar altında Türkçe ve kısa cevap ver:
1. Ürün Türü / Kategori
2. Renk ve Desen
3. Yaka Tipi ve Dekolte Durumu
4. Kol Boyu ve Kesim / Kalıp
5. Kısa Stil Özeti"""


def resize_to_jpeg_data_url(
    raw_bytes: bytes,
    max_edge: int = 768,
    quality: int = 85,
) -> tuple[str, tuple[int, int], float]:
    """Görseli en-boy oranını koruyarak küçültür ve base64 JPEG data URL döner."""
    with Image.open(BytesIO(raw_bytes)) as img:
        img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[3])
            img = bg
        elif img.mode != "RGB":
            img = img.convert("RGB")

        img.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
        buf = BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=True)
        jpeg_bytes = buf.getvalue()
        encoded = base64.b64encode(jpeg_bytes).decode("utf-8")
        return f"data:image/jpeg;base64,{encoded}", img.size, len(jpeg_bytes) / 1024.0


def _split_model_key(model_key: str) -> tuple[str, str]:
    if "::" in model_key:
        provider, model_id = model_key.split("::", 1)
        return provider.strip().lower(), model_id.strip()
    return "nvidia", model_key.strip()


def build_vlm(model_key: str, max_tokens: int, temperature: float) -> ChatOpenAI:
    """research/vision/.env anahtarlarıyla OpenRouter veya NVIDIA NIM istemcisi oluşturur."""
    provider, model_id = _split_model_key(model_key)
    if provider == "openrouter":
        api_key = os.getenv("OPENROUTER_API_KEY", "").strip()
        if not api_key:
            raise ValueError("OPENROUTER_API_KEY bulunamadı! research/vision/.env dosyasına ekleyin.")
        return ChatOpenAI(
            model=model_id,
            base_url=OPENROUTER_BASE_URL,
            api_key=api_key,
            temperature=temperature,
            max_tokens=max_tokens,
        )

    api_key = os.getenv("NVIDIA_API_KEY", "").strip()
    if not api_key:
        raise ValueError("NVIDIA_API_KEY bulunamadı! research/vision/.env dosyasına ekleyin.")
    return ChatOpenAI(
        model=model_id,
        base_url=NVIDIA_BASE_URL,
        api_key=api_key,
        temperature=temperature,
        max_tokens=max_tokens,
    )


st.set_page_config(page_title="PickWise Vision Lab", page_icon="👁️", layout="wide")
st.title("👁️ PickWise Vision Lab")
st.caption("`research/vision/.env` içindeki `OPENROUTER_API_KEY` ve `NVIDIA_API_KEY` ile anlık görsel analizi.")

with st.sidebar:
    st.header("Model Ayarları")
    model_key = st.selectbox(
        "Vision Model",
        VLM_MODELS,
        index=0,
        format_func=lambda m: VLM_MODEL_LABELS.get(m, m),
    )
    auto_fallback = st.checkbox("5xx hatasında Gemma 4 26B (OpenRouter) fallback", value=True)
    max_edge = st.slider("Maks. Görsel Boyutu (px)", 384, 1280, 768, step=128)
    max_tokens = st.slider("Max Tokens", 200, 1500, 700, step=100)
    temperature = st.slider("Temperature", 0.0, 0.7, 0.1, step=0.05)

col_left, col_right = st.columns([1, 1.2], gap="large")

with col_left:
    uploaded = st.file_uploader("Görsel Seç", type=["png", "jpg", "jpeg", "webp"])
    prompt = st.text_area("Prompt", value=DEFAULT_PROMPT, height=200)
    run_btn = st.button(
        "Görseli Analiz Et",
        type="primary",
        width="stretch",
        disabled=uploaded is None,
    )

    if uploaded is not None:
        st.image(uploaded, caption=f"Seçilen görsel: {uploaded.name}", width="stretch")

with col_right:
    st.subheader("Model Çıktısı")
    if run_btn and uploaded is not None:
        try:
            t0 = time.perf_counter()
            data_url, resized_dim, kb_size = resize_to_jpeg_data_url(
                uploaded.getvalue(),
                max_edge=max_edge,
            )
            prep_time = time.perf_counter() - t0

            active_key = model_key or DEFAULT_MODEL_KEY
            llm = build_vlm(
                model_key=active_key,
                max_tokens=max_tokens,
                temperature=temperature,
            )
            msg = HumanMessage(
                content=[
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ]
            )

            with st.spinner(f"{VLM_MODEL_LABELS.get(active_key, active_key)} analiz ediyor..."):
                t1 = time.perf_counter()
                try:
                    response = llm.invoke([msg])
                except Exception as first_exc:
                    err_str = str(first_exc)
                    is_5xx = any(code in err_str for code in ("500", "502", "503", "504"))
                    if auto_fallback and active_key != FALLBACK_MODEL_KEY and is_5xx:
                        st.warning(
                            f"`{active_key}` sunucu hatası döndü; `{FALLBACK_MODEL_KEY}` ile devam ediliyor..."
                        )
                        active_key = FALLBACK_MODEL_KEY
                        fallback_llm = build_vlm(
                            model_key=active_key,
                            max_tokens=max_tokens,
                            temperature=temperature,
                        )
                        response = fallback_llm.invoke([msg])
                    else:
                        raise
                infer_time = time.perf_counter() - t1

            content = response.content if isinstance(response.content, str) else str(response.content)
            reasoning = response.additional_kwargs.get("reasoning_content") or response.additional_kwargs.get("reasoning")

            m1, m2, m3 = st.columns(3)
            m1.metric("Hazırlık", f"{prep_time:.2f} sn")
            m2.metric("Model Süresi", f"{infer_time:.2f} sn")
            m3.metric("Gönderilen Boyut", f"{resized_dim[0]}×{resized_dim[1]} ({kb_size:.0f} KB)")

            if content.strip():
                st.markdown(content)
            elif reasoning:
                st.warning("Model yalnızca reasoning çıktısı üretti:")
                st.markdown(str(reasoning))
            else:
                st.info("Model boş yanıt döndü.")

            if reasoning and content.strip():
                with st.expander("Reasoning / Düşünce Adımı"):
                    st.markdown(str(reasoning))

        except Exception as exc:
            st.error(f"Hata: {exc}")
    else:
        st.info("Sol taraftan bir görsel seçip **Görseli Analiz Et** butonuna bas.")
