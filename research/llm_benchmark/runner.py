"""Benchmark execution orchestrator saving cumulative results to results.json."""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

from providers import call_model
from store import BenchmarkStore, utc_now_iso
from suites import (
    aggregate_metrics,
    evaluate_case,
    filter_suite_cases,
    get_suite,
    parse_json_lenient,
)


def _build_custom_suite(custom_case: dict[str, Any]) -> dict[str, Any]:
    prompt = str(custom_case.get("prompt") or "").strip()
    if not prompt:
        raise ValueError("Özel test prompt'u boş olamaz.")

    required_keys_raw = custom_case.get("required_keys") or []
    if isinstance(required_keys_raw, str):
        required_keys = [k.strip() for k in required_keys_raw.split(",") if k.strip()]
    else:
        required_keys = [str(k).strip() for k in required_keys_raw if str(k).strip()]

    must_contain_raw = custom_case.get("must_contain") or []
    if isinstance(must_contain_raw, str):
        must_contain = [k.strip() for k in must_contain_raw.split(",") if k.strip()]
    else:
        must_contain = [str(k).strip() for k in must_contain_raw if str(k).strip()]

    must_not_raw = custom_case.get("must_not_contain") or []
    if isinstance(must_not_raw, str):
        must_not = [k.strip() for k in must_not_raw.split(",") if k.strip()]
    else:
        must_not = [str(k).strip() for k in must_not_raw if str(k).strip()]

    return {
        "id": "custom",
        "name": "Özel Prompt Testi",
        "target_route": "both",
        "agent_role": "custom",
        "cases": [
            {
                "id": "custom_1",
                "title": str(custom_case.get("title") or "Özel Görev").strip(),
                "system_prompt": str(
                    custom_case.get("system_prompt") or "Follow the user's instructions carefully."
                ).strip(),
                "prompt": prompt,
                "expect_json": bool(custom_case.get("expect_json")),
                "required_keys": required_keys,
                "must_contain_any": must_contain,
                "must_not_contain": must_not,
                "max_tokens": int(custom_case.get("max_tokens") or 512),
                "temperature": float(custom_case.get("temperature") or 0.1),
                "agent_role": "custom",
                "target_route": "both",
                "difficulty": "medium",
                "tier": "smoke",
            }
        ],
    }


def _score_with_judge(
    judge_model: dict[str, Any],
    case: dict[str, Any],
    evaluated: dict[str, Any],
    env_path: Path,
) -> tuple[float | None, str | None]:
    parts: list[str] = []
    if isinstance(case.get("messages"), list) and case["messages"]:
        convo_lines = []
        for msg in case["messages"]:
            role = msg.get("role", "user")
            content = msg.get("content", "")
            if msg.get("tool_calls"):
                content = f"{content}\nTOOL_CALLS: {json.dumps(msg['tool_calls'], ensure_ascii=False)}".strip()
            convo_lines.append(f"[{role}] {content}")
        parts.append("Conversation context:\n" + "\n".join(convo_lines))
    else:
        parts.append(f"Task prompt:\n{case.get('prompt', '')}")

    rubric = str(case.get("judge_rubric") or "").strip()
    if rubric:
        parts.append(f"Evaluation rubric:\n{rubric}")

    tool_calls = evaluated.get("tool_calls") or []
    if tool_calls:
        parts.append(f"Candidate tool calls:\n{json.dumps(tool_calls, ensure_ascii=False, indent=2)}")

    raw_output = str(evaluated.get("raw_output") or "").strip()
    parts.append(f"Candidate text answer:\n{raw_output or '(no text answer)'}")

    messages = [
        {
            "role": "system",
            "content": (
                "You are a strict LLM evaluation judge for PickWise AI e-commerce assistant. "
                "Score the candidate response from 1 to 5 "
                "(1=wrong/broken/hallucinated, 3=acceptable with minor issues, 5=accurate, natural Turkish, grounded, follows all rules). "
                'Return ONLY JSON: {"score": int, "reason": "<short Turkish reason>"}'
            ),
        },
        {
            "role": "user",
            "content": "\n\n".join(parts),
        },
    ]
    res = call_model(
        provider=judge_model["provider"],
        model_id=judge_model["model_id"],
        messages=messages,
        env_path=env_path,
        temperature=0.0,
        max_tokens=180,
        json_mode=True,
        timeout=35.0,
    )
    if not res.get("ok"):
        return None, f"Hakem hatası: {res.get('error')}"
    parsed, _, err = parse_json_lenient(res.get("content", ""))
    if err or not parsed or "score" not in parsed:
        return None, "Hakem geçerli JSON puan döndürmedi."
    try:
        score = max(1.0, min(5.0, float(parsed["score"])))
    except (TypeError, ValueError):
        return None, "Hakem puanı sayısal değil."
    reason = str(parsed.get("reason") or "").strip()
    return round(score, 2), reason


def run_benchmark(
    store: BenchmarkStore,
    env_path: Path,
    model_entry_id: str,
    suite_id: str,
    *,
    tier: str = "full",
    delay_s: float = 1.0,
    judge_model_entry_id: str | None = None,
    custom_case: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run one suite (or route pack / custom prompt) on a saved model and persist to results.json."""
    model = store.get_model(model_entry_id)
    if model is None:
        raise ValueError(f"Model bulunamadı: {model_entry_id}")

    normalized_tier = "smoke" if str(tier or "full").strip().lower() == "smoke" else "full"

    if suite_id == "custom" or custom_case is not None:
        suite = _build_custom_suite(custom_case or {})
    else:
        found = get_suite(suite_id)
        if found is None:
            raise ValueError(f"Geçersiz analiz seti: {suite_id}")
        suite = filter_suite_cases(found, tier=normalized_tier)

    judge_model = store.get_model(judge_model_entry_id) if judge_model_entry_id else None
    case_results: list[dict[str, Any]] = []
    cases = suite["cases"]

    for idx, case in enumerate(cases):
        case_with_meta = dict(case)
        case_with_meta.setdefault("agent_role", suite.get("agent_role", suite["id"]))
        case_with_meta.setdefault("target_route", suite.get("target_route", "both"))

        if isinstance(case_with_meta.get("messages"), list) and case_with_meta["messages"]:
            messages: list[dict[str, Any]] = [
                {"role": "system", "content": case_with_meta["system_prompt"]},
                *case_with_meta["messages"],
            ]
        else:
            messages = [
                {"role": "system", "content": case_with_meta["system_prompt"]},
                {"role": "user", "content": case_with_meta["prompt"]},
            ]

        call_res = call_model(
            provider=model["provider"],
            model_id=model["model_id"],
            messages=messages,
            env_path=env_path,
            temperature=float(case_with_meta.get("temperature", 0.1)),
            max_tokens=int(case_with_meta.get("max_tokens", 400)),
            json_mode=bool(case_with_meta.get("expect_json")),
            tools=case_with_meta.get("tools"),
            tool_choice=case_with_meta.get("tool_choice"),
            stream=bool(case_with_meta.get("stream", True)),
            timeout=45.0,
        )
        evaluated = evaluate_case(case_with_meta, call_res)

        if judge_model and evaluated["ok"] and (evaluated["raw_output"].strip() or evaluated["tool_calls"]):
            j_score, j_reason = _score_with_judge(
                judge_model,
                case_with_meta,
                evaluated,
                env_path,
            )
            evaluated["judge_score"] = j_score
            evaluated["judge_reason"] = j_reason

        case_results.append(evaluated)

        if delay_s > 0 and idx < len(cases) - 1:
            time.sleep(delay_s)

    metrics, failure_breakdown = aggregate_metrics(
        case_results,
        input_price_per_1m=float(model.get("input_price_per_1m") or 0.0),
        output_price_per_1m=float(model.get("output_price_per_1m") or 0.0),
    )

    run_record = {
        "run_id": str(uuid.uuid4())[:8],
        "timestamp": utc_now_iso(),
        "model_entry_id": model["id"],
        "provider": model["provider"],
        "model_id": model["model_id"],
        "label": model.get("label") or model["model_id"],
        "suite_id": suite["id"],
        "suite_name": suite["name"],
        "tier": normalized_tier,
        "target_route": suite.get("target_route", "both"),
        "agent_role": suite.get("agent_role", suite["id"]),
        "judge_label": (judge_model.get("label") or judge_model["model_id"]) if judge_model else None,
        "self_judge_warning": bool(judge_model and judge_model["id"] == model["id"]),
        "metrics": metrics,
        "failure_breakdown": failure_breakdown,
        "cases": case_results,
    }
    return store.append_result(run_record)
