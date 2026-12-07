import asyncio
import base64
from io import BytesIO
from pathlib import Path

import httpx
from PIL import Image, ImageOps

from app.config import settings


def _resize_and_encode_jpeg(raw_bytes: bytes) -> str:
    """Resize oversized images preserving aspect ratio and encode as compact base64 JPEG."""
    with Image.open(BytesIO(raw_bytes)) as img:
        # Fix mobile camera rotation metadata (EXIF orientation)
        img = ImageOps.exif_transpose(img)

        # Composite transparent PNGs onto a white background so dark garments stay visible
        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            background = Image.new("RGB", rgba.size, (255, 255, 255))
            background.paste(rgba, mask=rgba.split()[3])
            img = background
        elif img.mode != "RGB":
            img = img.convert("RGB")

        # Downscale in-place only if width or height exceeds the configured max edge
        max_edge = settings.vision_max_image_size
        img.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)

        buffer = BytesIO()
        img.save(buffer, format="JPEG", quality=settings.vision_jpeg_quality, optimize=True)
        encoded = base64.b64encode(buffer.getvalue()).decode("utf-8")
        return f"data:image/jpeg;base64,{encoded}"


async def _load_raw_bytes(image_source: str) -> bytes:
    """Resolve raw image bytes from a data URL, HTTP URL, local file path, or base64 string."""
    source = image_source.strip()

    if source.startswith("data:image/"):
        _, b64_part = source.split(",", 1)
        return base64.b64decode(b64_part)

    if source.startswith(("http://", "https://")):
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            response = await client.get(source)
            response.raise_for_status()
            return response.content

    path = Path(source)
    if path.is_file():
        return path.read_bytes()

    return base64.b64decode(source)


async def to_image_data_url(image_source: str) -> str:
    """Load, downscale, and normalize any image input into a compact VLM-ready data URL."""
    raw_bytes = await _load_raw_bytes(image_source)
    # Run CPU-bound Pillow decode/resize in a worker thread to keep the event loop non-blocking
    return await asyncio.to_thread(_resize_and_encode_jpeg, raw_bytes)