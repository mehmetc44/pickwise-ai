"""Online model metadata & live performance fetcher (OpenRouter catalog & endpoints API)."""

from __future__ import annotations

import json
import statistics
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from providers import load_provider_env
from store import utc_now_iso

OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"
_CATALOG_TTL_S = 600.0
_CATALOG_CACHE: dict[str, Any] = {"ts": 0.0, "models": []}

_ALIASES: dict[str, str] = {
    "deepseek-chat": "deepseek/deepseek-chat",
    "deepseek-reasoner": "deepseek/deepseek-r1",
    "gemini-2.5-flash": "google/gemini-2.5-flash",
    "gemma-3-4b-it": "google/gemma-3-4b-it",
    "llama-3.1-8b-instant": "meta-llama/llama-3.1-8b-instruct",
    "llama-3.3-70b-versatile": "meta-llama/llama-3.3-70b-instruct",
}

_NOTABLE_PARAMS = {
    "tools",
    "structured_outputs",
    "response_format",
    "reasoning",
    "include_reasoning",
    "web_search_options",
    "top_p",
    "temperature",
}


def _to_price_per_1m(raw: Any) -> float | None:
    if raw is None or raw == "":
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    if val < 0:
        return None
    return round(val * 1_000_000.0, 4)


def _to_float(raw: Any) -> float | None:
    if raw is None or raw == "":
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _to_int(raw: Any) -> int | None:
    if raw is None or raw == "":
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _normalize_uptime(raw: Any) -> float | None:
    val = _to_float(raw)
    if val is None:
        return None
    if 0.0 <= val <= 1.0:
        val *= 100.0
    return round(val, 2)


def _http_get_json(url: str, headers: dict[str, str], timeout: float) -> dict[str, Any]:
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _get_openrouter_catalog(headers: dict[str, str], timeout: float) -> list[dict[str, Any]]:
    now = time.monotonic()
    if _CATALOG_CACHE["models"] and (now - float(_CATALOG_CACHE["ts"])) < _CATALOG_TTL_S:
        return _CATALOG_CACHE["models"]
    payload = _http_get_json(OPENROUTER_MODELS_URL, headers=headers, timeout=timeout)
    data = payload.get("data")
    models = data if isinstance(data, list) else []
    if models:
        _CATALOG_CACHE["ts"] = now
        _CATALOG_CACHE["models"] = models
    return models


def resolve_openrouter_id(
    provider: str,
    model_id: str,
    catalog_models: list[dict[str, Any]],
) -> tuple[str | None, dict[str, Any] | None]:
    """Resolve a provider-specific model ID to its OpenRouter canonical ID and catalog entry."""
    raw = str(model_id or "").strip()
    if not raw:
        return None, None
    base = raw.split(":", 1)[0].strip()
    prov = str(provider or "").strip().lower()

    candidates: list[str] = []
    for cand in (
        raw,
        base,
        _ALIASES.get(raw.lower()),
        _ALIASES.get(base.lower()),
    ):
        if cand and cand not in candidates:
            candidates.append(cand)

    if base.lower().startswith("meta/"):
        alt = "meta-llama/" + base.split("/", 1)[1]
        if alt not in candidates:
            candidates.append(alt)

    if "/" not in base and prov:
        alt = f"{prov}/{base}"
        if alt not in candidates:
            candidates.append(alt)

    # Exact match by id or canonical_slug (case-insensitive)
    for cand in candidates:
        cand_lower = cand.lower()
        for item in catalog_models:
            item_id = str(item.get("id") or "").strip()
            slug = str(item.get("canonical_slug") or "").strip()
            if item_id.lower() == cand_lower or (slug and slug.lower() == cand_lower):
                return item_id, item

    # Fallback: match by model slug after "/"
    target_slug = base.split("/")[-1].lower()
    if target_slug:
        for item in catalog_models:
            item_id = str(item.get("id") or "").strip()
            item_slug = item_id.split("/")[-1].split(":", 1)[0].lower()
            if item_slug == target_slug:
                return item_id, item

    if "/" in base:
        return base, None

    return None, None


def _extract_metric_p(metric: Any, key: str) -> float | None:
    if isinstance(metric, dict):
        return _to_float(metric.get(key))
    if key == "p50":
        return _to_float(metric)
    return None


def parse_online_specs(
    matched_id: str,
    catalog_entry: dict[str, Any] | None,
    endpoints_payload: dict[str, Any] | None,
    endpoints_url: str,
) -> dict[str, Any]:
    """Normalize OpenRouter model catalog + endpoints payload into a compact specs dict."""
    cat = catalog_entry or {}
    ep_data = (endpoints_payload or {}).get("data") if isinstance(endpoints_payload, dict) else {}
    if not isinstance(ep_data, dict):
        ep_data = {}

    raw_endpoints = ep_data.get("endpoints") if isinstance(ep_data.get("endpoints"), list) else []
    arch = ep_data.get("architecture") or cat.get("architecture") or {}
    if not isinstance(arch, dict):
        arch = {}

    top_provider = cat.get("top_provider") or {}
    if not isinstance(top_provider, dict):
        top_provider = {}

    cat_pricing = cat.get("pricing") or {}
    if not isinstance(cat_pricing, dict):
        cat_pricing = {}

    provider_summaries: list[dict[str, Any]] = []
    lat50_vals: list[float] = []
    lat90_vals: list[float] = []
    tps50_vals: list[float] = []
    uptime_vals: list[float] = []
    max_comp_vals: list[int] = []
    ctx_vals: list[int] = []

    for ep in raw_endpoints:
        if not isinstance(ep, dict):
            continue
        lat50 = _extract_metric_p(ep.get("latency_last_30m"), "p50")
        lat90 = _extract_metric_p(ep.get("latency_last_30m"), "p90")
        tps50 = _extract_metric_p(ep.get("throughput_last_30m"), "p50")
        uptime = _normalize_uptime(ep.get("uptime_last_30m"))
        ep_ctx = _to_int(ep.get("context_length"))
        ep_max_comp = _to_int(ep.get("max_completion_tokens"))
        ep_pricing = ep.get("pricing") if isinstance(ep.get("pricing"), dict) else {}

        if lat50 is not None:
            lat50_vals.append(lat50)
        if lat90 is not None:
            lat90_vals.append(lat90)
        if tps50 is not None:
            tps50_vals.append(tps50)
        if uptime is not None:
            uptime_vals.append(uptime)
        if ep_ctx is not None:
            ctx_vals.append(ep_ctx)
        if ep_max_comp is not None:
            max_comp_vals.append(ep_max_comp)

        provider_summaries.append(
            {
                "provider_name": str(ep.get("provider_name") or ep.get("name") or "-"),
                "quantization": ep.get("quantization") or None,
                "context_length": ep_ctx,
                "latency_p50_ms": round(lat50, 1) if lat50 is not None else None,
                "throughput_p50_tps": round(tps50, 1) if tps50 is not None else None,
                "uptime_pct": uptime,
                "pricing_prompt_per_1m": _to_price_per_1m(ep_pricing.get("prompt")),
                "pricing_completion_per_1m": _to_price_per_1m(ep_pricing.get("completion")),
            }
        )

    raw_params = cat.get("supported_parameters") or []
    if not isinstance(raw_params, list):
        raw_params = []
    supported_params = [str(p) for p in raw_params if str(p) in _NOTABLE_PARAMS]

    description = str(ep_data.get("description") or cat.get("description") or "").strip()
    if len(description) > 300:
        description = description[:297].rstrip() + "..."

    context_length = _to_int(cat.get("context_length")) or (max(ctx_vals) if ctx_vals else None)
    max_completion_tokens = _to_int(top_provider.get("max_completion_tokens")) or (
        max(max_comp_vals) if max_comp_vals else None
    )

    in_mods = arch.get("input_modalities") if isinstance(arch.get("input_modalities"), list) else []
    out_mods = arch.get("output_modalities") if isinstance(arch.get("output_modalities"), list) else []

    pricing_in = _to_price_per_1m(cat_pricing.get("prompt"))
    pricing_out = _to_price_per_1m(cat_pricing.get("completion"))
    if pricing_in is None and provider_summaries:
        in_prices = [p["pricing_prompt_per_1m"] for p in provider_summaries if p["pricing_prompt_per_1m"] is not None]
        if in_prices:
            pricing_in = min(in_prices)
    if pricing_out is None and provider_summaries:
        out_prices = [
            p["pricing_completion_per_1m"] for p in provider_summaries if p["pricing_completion_per_1m"] is not None
        ]
        if out_prices:
            pricing_out = min(out_prices)

    return {
        "source": "openrouter",
        "matched_id": matched_id,
        "endpoints_url": endpoints_url,
        "name": str(ep_data.get("name") or cat.get("name") or matched_id),
        "description": description,
        "context_length": context_length,
        "max_completion_tokens": max_completion_tokens,
        "modality": arch.get("modality") or None,
        "input_modalities": [str(x) for x in in_mods],
        "output_modalities": [str(x) for x in out_mods],
        "tokenizer": arch.get("tokenizer") or None,
        "pricing_prompt_per_1m": pricing_in,
        "pricing_completion_per_1m": pricing_out,
        "supported_parameters": supported_params,
        "latency_p50_ms": round(statistics.median(lat50_vals), 1) if lat50_vals else None,
        "latency_p90_ms": round(statistics.median(lat90_vals), 1) if lat90_vals else None,
        "throughput_p50_tps": round(statistics.median(tps50_vals), 1) if tps50_vals else None,
        "uptime_pct": round(statistics.median(uptime_vals), 2) if uptime_vals else None,
        "providers": provider_summaries[:6],
        "fetched_at": utc_now_iso(),
    }


def fetch_model_online_specs(
    provider: str,
    model_id: str,
    env_path: Path,
    timeout: float = 12.0,
) -> dict[str, Any]:
    """Fetch model specs and live 30m latency/throughput stats from OpenRouter API."""
    env = load_provider_env(env_path)
    api_key = env.get("OPENROUTER_API_KEY", "")
    headers: dict[str, str] = {
        "Accept": "application/json",
        "User-Agent": "LLM-Benchmark-Studio/1.0",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    catalog_models: list[dict[str, Any]] = []
    catalog_err: str | None = None
    try:
        catalog_models = _get_openrouter_catalog(headers=headers, timeout=timeout)
    except Exception as exc:
        catalog_err = str(exc)

    matched_id, catalog_entry = resolve_openrouter_id(provider, model_id, catalog_models)
    if not matched_id:
        reason = f"OpenRouter kataloğunda eşleşen model bulunamadı: {model_id}"
        if catalog_err:
            reason += f" (katalog hatası: {catalog_err})"
        return {"ok": False, "error": reason, "specs": None}

    ep_slug = matched_id.split(":", 1)[0]
    if "/" not in ep_slug:
        return {
            "ok": False,
            "error": f"Geçersiz OpenRouter slug: {matched_id}",
            "specs": None,
        }
    author, slug = ep_slug.split("/", 1)
    endpoints_url = (
        f"{OPENROUTER_MODELS_URL}/{urllib.parse.quote(author, safe='')}/"
        f"{urllib.parse.quote(slug, safe='')}/endpoints"
    )

    endpoints_payload: dict[str, Any] | None = None
    ep_err: str | None = None
    try:
        endpoints_payload = _http_get_json(endpoints_url, headers=headers, timeout=timeout)
    except urllib.error.HTTPError as exc:
        ep_err = f"HTTP {exc.code}"
    except Exception as exc:
        ep_err = str(exc)

    if catalog_entry is None and endpoints_payload is None:
        msg = f"OpenRouter'dan bilgi alınamadı ({matched_id}): {ep_err or catalog_err or 'bulunamadı'}"
        print(f"[CATALOG] GET {endpoints_url} | model={model_id} | ERR: {msg}", flush=True)
        return {"ok": False, "error": msg, "specs": None}

    specs = parse_online_specs(matched_id, catalog_entry, endpoints_payload, endpoints_url)
    print(
        f"[CATALOG] GET {endpoints_url} | model={model_id} | match={matched_id} | "
        f"endpoints={len(specs['providers'])}",
        flush=True,
    )
    return {"ok": True, "specs": specs, "error": None}
