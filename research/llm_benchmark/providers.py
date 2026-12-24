"""OpenAI-compatible provider registry, dynamic .env loader, and live model calls."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from dotenv import dotenv_values
from openai import OpenAI

PROVIDERS: dict[str, dict[str, Any]] = {
    "openrouter": {
        "key": "openrouter",
        "label": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "env_key": "OPENROUTER_API_KEY",
        "default_headers": {
            "HTTP-Referer": "http://localhost:8787",
            "X-Title": "LLM Benchmark Studio",
        },
        "examples": [
            "liquid/lfm-3-1.7b:free",
            "google/gemma-3-4b-it:free",
            "google/gemma-4-26b-a4b-it:free",
        ],
    },
    "groq": {
        "key": "groq",
        "label": "Groq",
        "base_url": "https://api.groq.com/openai/v1",
        "env_key": "GROQ_API_KEY",
        "default_headers": {},
        "examples": [
            "llama-3.1-8b-instant",
            "llama-3.3-70b-versatile",
        ],
    },
    "deepseek": {
        "key": "deepseek",
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com",
        "env_key": "DEEPSEEK_API_KEY",
        "default_headers": {},
        "examples": [
            "deepseek-chat",
            "deepseek-reasoner",
        ],
    },
    "google": {
        "key": "google",
        "label": "Google AI Studio",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "env_key": "GOOGLE_API_KEY",
        "default_headers": {},
        "examples": [
            "gemini-2.5-flash",
            "gemma-3-4b-it",
        ],
    },
    "nvidia": {
        "key": "nvidia",
        "label": "NVIDIA NIM",
        "base_url": "https://integrate.api.nvidia.com/v1",
        "env_key": "NVIDIA_API_KEY",
        "default_headers": {},
        "examples": [
            "google/gemma-4-26b-a4b-it",
            "meta/llama-3.1-8b-instruct",
        ],
    },
}


def load_provider_env(env_path: Path) -> dict[str, str]:
    """Dynamically load provider API keys from env_path merged over os.environ."""
    merged: dict[str, str] = {}
    for k, v in os.environ.items():
        if isinstance(v, str) and v.strip():
            merged[k] = v.strip()

    if env_path.exists():
        file_values = dotenv_values(env_path)
        for k, v in file_values.items():
            if isinstance(v, str):
                cleaned = v.strip()
                if cleaned:
                    merged[k] = cleaned
                elif k in merged:
                    # Keep os.environ fallback if file entry is blank
                    continue
    return merged


def get_provider_statuses(env_path: Path) -> list[dict[str, Any]]:
    """Return provider metadata with configured boolean (never exposes secret values)."""
    env = load_provider_env(env_path)
    statuses: list[dict[str, Any]] = []
    for meta in PROVIDERS.values():
        env_key = meta["env_key"]
        statuses.append(
            {
                "key": meta["key"],
                "label": meta["label"],
                "env_key": env_key,
                "configured": bool(env.get(env_key)),
                "base_url": meta["base_url"],
                "examples": list(meta["examples"]),
            }
        )
    return statuses


def _extract_usage(response: Any) -> tuple[int, int, int]:
    usage = getattr(response, "usage", None)
    if usage is None:
        return 0, 0, 0
    prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
    completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
    total_tokens = int(getattr(usage, "total_tokens", 0) or (prompt_tokens + completion_tokens))
    return prompt_tokens, completion_tokens, total_tokens


def _is_response_format_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "response_format" in msg or "json_object" in msg or "structured" in msg


def _is_tool_unsupported_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(
        tok in msg
        for tok in (
            "does not support tools",
            "tool use",
            "function calling",
            "tools is not supported",
            "tool_choice",
            "support for tools",
        )
    )


def _normalize_tool_calls(raw_calls: list[dict[str, Any]] | list[Any]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for tc in raw_calls:
        if isinstance(tc, dict):
            fn = tc.get("function") or {}
            name = str(fn.get("name") or tc.get("name") or "").strip()
            raw_args = fn.get("arguments") if isinstance(fn, dict) else ""
        else:
            fn = getattr(tc, "function", None)
            name = str(getattr(fn, "name", "") or "").strip()
            raw_args = getattr(fn, "arguments", "") if fn is not None else ""

        if isinstance(raw_args, dict):
            normalized.append(
                {
                    "name": name,
                    "arguments": raw_args,
                    "raw_arguments": json.dumps(raw_args, ensure_ascii=False),
                    "arguments_valid": True,
                }
            )
            continue

        raw_str = str(raw_args or "").strip()
        if not raw_str:
            normalized.append(
                {
                    "name": name,
                    "arguments": {},
                    "raw_arguments": "{}",
                    "arguments_valid": True,
                }
            )
            continue

        try:
            parsed = json.loads(raw_str)
            valid = isinstance(parsed, dict)
            normalized.append(
                {
                    "name": name,
                    "arguments": parsed if valid else None,
                    "raw_arguments": raw_str,
                    "arguments_valid": valid,
                }
            )
        except json.JSONDecodeError:
            normalized.append(
                {
                    "name": name,
                    "arguments": None,
                    "raw_arguments": raw_str,
                    "arguments_valid": False,
                }
            )
    return normalized


def call_model(
    provider: str,
    model_id: str,
    messages: list[dict[str, Any]],
    env_path: Path,
    *,
    temperature: float = 0.1,
    max_tokens: int = 512,
    json_mode: bool = False,
    tools: list[dict[str, Any]] | None = None,
    tool_choice: Any = None,
    stream: bool = False,
    timeout: float = 45.0,
) -> dict[str, Any]:
    """Send a chat completion request to any configured OpenAI-compatible provider."""
    provider_key = provider.strip().lower()
    if provider_key not in PROVIDERS:
        return {
            "ok": False,
            "content": "",
            "latency_s": 0.0,
            "ttft_s": None,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "tps": 0.0,
            "json_mode_fallback": False,
            "tool_calls": [],
            "tool_unsupported": False,
            "request_url": None,
            "error": f"Bilinmeyen provider: {provider}",
        }

    meta = PROVIDERS[provider_key]
    request_url = f"{meta['base_url'].rstrip('/')}/chat/completions"
    env = load_provider_env(env_path)
    api_key = env.get(meta["env_key"], "")
    if not api_key:
        return {
            "ok": False,
            "content": "",
            "latency_s": 0.0,
            "ttft_s": None,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "tps": 0.0,
            "json_mode_fallback": False,
            "tool_calls": [],
            "tool_unsupported": False,
            "request_url": request_url,
            "error": f"{meta['env_key']} eksik. Lütfen llm_benchmark/.env dosyasını doldurun.",
        }

    client = OpenAI(
        api_key=api_key,
        base_url=meta["base_url"],
        timeout=timeout,
        default_headers=meta["default_headers"] or None,
    )

    started = time.perf_counter()
    json_mode_fallback = False
    ttft_s: float | None = None
    content = ""
    raw_tool_calls: list[Any] = []
    prompt_tokens = 0
    completion_tokens = 0
    total_tokens = 0

    try:
        kwargs: dict[str, Any] = {
            "model": model_id.strip(),
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            kwargs["tools"] = tools
            if tool_choice is not None:
                kwargs["tool_choice"] = tool_choice
        elif json_mode:
            kwargs["response_format"] = {"type": "json_object"}

        def _run_non_stream(call_kwargs: dict[str, Any]) -> tuple[str, list[Any], int, int, int]:
            nonlocal json_mode_fallback
            try:
                response = client.chat.completions.create(**call_kwargs)
            except Exception as exc:
                if json_mode and not tools and _is_response_format_error(exc):
                    json_mode_fallback = True
                    retry_kwargs = dict(call_kwargs)
                    retry_kwargs.pop("response_format", None)
                    response = client.chat.completions.create(**retry_kwargs)
                else:
                    raise

            text = ""
            t_calls: list[Any] = []
            choices = getattr(response, "choices", None) or []
            if choices:
                message = getattr(choices[0], "message", None)
                if message is not None:
                    raw_content = getattr(message, "content", "")
                    if isinstance(raw_content, str):
                        text = raw_content
                    elif isinstance(raw_content, list):
                        text = "".join(
                            part.get("text", "") if isinstance(part, dict) else str(part)
                            for part in raw_content
                        )
                    msg_tools = getattr(message, "tool_calls", None)
                    if msg_tools:
                        t_calls = list(msg_tools)
            p_tok, c_tok, tot_tok = _extract_usage(response)
            return text, t_calls, p_tok, c_tok, tot_tok

        def _run_stream(call_kwargs: dict[str, Any]) -> tuple[str, list[dict[str, Any]], int, int, int, float | None]:
            stream_kwargs = dict(call_kwargs)
            stream_kwargs["stream"] = True
            stream_kwargs["stream_options"] = {"include_usage": True}
            resp_stream = client.chat.completions.create(**stream_kwargs)
            chunks_text: list[str] = []
            tc_map: dict[int, dict[str, Any]] = {}
            first_token_s: float | None = None
            p_tok = 0
            c_tok = 0
            tot_tok = 0
            for chunk in resp_stream:
                usage = getattr(chunk, "usage", None)
                if usage is not None:
                    up, uc, ut = _extract_usage(chunk)
                    if up or uc or ut:
                        p_tok, c_tok, tot_tok = up, uc, ut
                choices = getattr(chunk, "choices", None) or []
                if not choices:
                    continue
                delta = getattr(choices[0], "delta", None)
                if delta is None:
                    continue
                delta_content = getattr(delta, "content", None)
                if delta_content:
                    if first_token_s is None:
                        first_token_s = round(time.perf_counter() - started, 3)
                    chunks_text.append(str(delta_content))
                delta_tcs = getattr(delta, "tool_calls", None)
                if delta_tcs:
                    if first_token_s is None:
                        first_token_s = round(time.perf_counter() - started, 3)
                    for dtc in delta_tcs:
                        idx = int(getattr(dtc, "index", 0) or 0)
                        entry = tc_map.setdefault(idx, {"function": {"name": "", "arguments": ""}})
                        fn = getattr(dtc, "function", None)
                        if fn is not None:
                            fn_name = getattr(fn, "name", None)
                            fn_args = getattr(fn, "arguments", None)
                            if fn_name:
                                entry["function"]["name"] += str(fn_name)
                            if fn_args:
                                entry["function"]["arguments"] += str(fn_args)
            ordered_tcs = [tc_map[i] for i in sorted(tc_map)]
            return "".join(chunks_text), ordered_tcs, p_tok, c_tok, tot_tok, first_token_s

        if stream:
            try:
                content, raw_tool_calls, prompt_tokens, completion_tokens, total_tokens, ttft_s = _run_stream(kwargs)
            except Exception as stream_exc:
                # If the provider rejects streaming options or tool streaming, retry non-stream once.
                if tools and _is_tool_unsupported_error(stream_exc):
                    raise
                content, raw_tool_calls, prompt_tokens, completion_tokens, total_tokens = _run_non_stream(kwargs)
                ttft_s = None
        else:
            content, raw_tool_calls, prompt_tokens, completion_tokens, total_tokens = _run_non_stream(kwargs)

        latency_s = time.perf_counter() - started
        tool_calls = _normalize_tool_calls(raw_tool_calls)
        tps = round(completion_tokens / latency_s, 2) if latency_s > 0 and completion_tokens > 0 else 0.0

        print(
            f"[LLM] POST {request_url} | model={model_id.strip()} | OK "
            f"(total={round(latency_s, 3)}s, ttft={ttft_s}s)",
            flush=True,
        )

        return {
            "ok": True,
            "content": content,
            "latency_s": round(latency_s, 3),
            "ttft_s": ttft_s,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
            "tps": tps,
            "json_mode_fallback": json_mode_fallback,
            "tool_calls": tool_calls,
            "tool_unsupported": False,
            "request_url": request_url,
            "error": None,
        }
    except Exception as exc:
        latency_s = time.perf_counter() - started
        tool_unsupported = bool(tools) and _is_tool_unsupported_error(exc)
        print(
            f"[LLM] POST {request_url} | model={model_id.strip()} | ERR "
            f"({round(latency_s, 3)}s): {exc}",
            flush=True,
        )
        return {
            "ok": False,
            "content": "",
            "latency_s": round(latency_s, 3),
            "ttft_s": ttft_s,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "tps": 0.0,
            "json_mode_fallback": json_mode_fallback,
            "tool_calls": [],
            "tool_unsupported": tool_unsupported,
            "request_url": request_url,
            "error": str(exc),
        }
    finally:
        client.close()


def ping_model(provider: str, model_id: str, env_path: Path) -> dict[str, Any]:
    """Quick connectivity test verifying a provider+model responds."""
    return call_model(
        provider=provider,
        model_id=model_id,
        messages=[{"role": "user", "content": "Reply with exactly: OK"}],
        env_path=env_path,
        temperature=0.0,
        max_tokens=16,
        json_mode=False,
        stream=False,
        timeout=25.0,
    )
