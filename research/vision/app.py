"""Vision-Language (VLM) Lab — Görsel Analiz Arayüzü (Streamlit + NVIDIA NIM)."""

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

NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1"
NVIDIA_MODEL_LABELS = {
    "nvidia/nemotron-3.5-super-vl-120b-a12b": "nvidia/nemotron-3.5-super-vl-120b-a12b (120B / 12B aktif MoE)",
    "z-ai/glm-5-3-flash": "z-ai/glm-5-3-flash (320B / 18B aktif MoE)",
    "stepfun-ai/step-5-preview": "stepfun-ai/step-5-preview (~600B / 27B aktif MoE)",
    "thinkingmachines/inkling-2-small": "thinkingmachines/inkling-2-small (MoE)",
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning (30B / 3B aktif MoE)",
}
NVIDIA_MODELS = list(NVIDIA_MODEL_LABELS.keys())
NVIDIA_DEFAULT_MODEL = NVIDIA_MODELS[0]
NVIDIA_FALLBACK_MODEL = "z-ai/glm-5-3-flash"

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


def build_nvidia_vlm(model: str, max_tokens: int, temperature: float) -> ChatOpenAI:
    """research/vision/.env içindeki NVIDIA_API_KEY ile NVIDIA NIM istemcisi oluşturur."""
    api_key = os.getenv("NVIDIA_API_KEY", "").strip()
    if not api_key:
        raise ValueError("NVIDIA_API_KEY bulunamadı! research/vision/.env dosyasına ekleyin.")
    return ChatOpenAI(
        model=model,
        base_url=NVIDIA_BASE_URL,
        api_key=api_key,
        temperature=temperature,
        max_tokens=max_tokens,
    )


st.set_page_config(page_title="PickWise Vision Lab", page_icon="👁️", layout="wide")
st.title("👁️ PickWise Vision Lab")
st.caption("`research/vision/.env` içindeki `NVIDIA_API_KEY` ile anlık görsel analizi.")

with st.sidebar:
    st.header("Model Ayarları")
    env_model = os.getenv("NVIDIA_VL_MODEL", NVIDIA_DEFAULT_MODEL)
    model_options = NVIDIA_MODELS if env_model in NVIDIA_MODELS else [env_model, *NVIDIA_MODELS]
    model_name = st.selectbox(
        "NVIDIA Model",
        model_options,
        index=0,
        format_func=lambda m: NVIDIA_MODEL_LABELS.get(m, m),
    )
    auto_fallback = st.checkbox("5xx hatasında GLM-5-3-Flash fallback", value=True)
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
        use_container_width=True,
        disabled=uploaded is None,
    )

    if uploaded is not None:
        st.image(uploaded, caption=f"Seçilen görsel: {uploaded.name}", use_container_width=True)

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

            llm = build_nvidia_vlm(
                model=model_name.strip() or NVIDIA_DEFAULT_MODEL,
                max_tokens=max_tokens,
                temperature=temperature,
            )
            msg = HumanMessage(
                content=[
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ]
            )

            active_model = model_name
            with st.spinner(f"{active_model} analiz ediyor..."):
                t1 = time.perf_counter()
                try:
                    response = llm.invoke([msg])
                except Exception as first_exc:
                    if auto_fallback and active_model != NVIDIA_FALLBACK_MODEL and "503" in str(first_exc):
                        st.warning(f"`{active_model}` 503 döndü; `{NVIDIA_FALLBACK_MODEL}` ile devam ediliyor...")
                        active_model = NVIDIA_FALLBACK_MODEL
                        fallback_llm = build_nvidia_vlm(
                            model=active_model,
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

