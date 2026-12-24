"""Benchmark suites, deterministic evaluators, failure taxonomy, and metrics aggregation."""

from __future__ import annotations

import json
import math
import re
import statistics
from pathlib import Path
from typing import Any

_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE | re.DOTALL)
_PRODUCT_IDS_RE = re.compile(r"\[PRODUCT_IDS:\s*([^\]]*)\]", re.IGNORECASE)
_MD_TABLE_LINE_RE = re.compile(r"^\s*\|.+\|\s*$", re.MULTILINE)
_MD_TABLE_SEP_RE = re.compile(r"\|[\s:-]+\|")

_TYPE_MAP = {
    "str": str,
    "int": int,
    "float": (int, float),
    "bool": bool,
    "list": list,
    "dict": dict,
}

_DIFFICULTY_ORDER = ("easy", "medium", "hard")

_PACK_DEFS = (
    {
        "id": "pack_fast",
        "name": "Fast Route Paketi",
        "description": "Alışveriş Karar (Shopping Decision) ve Hız/Verimlilik setlerinin tamamı.",
        "target_route": "fast",
        "agent_role": "fast_pack",
    },
    {
        "id": "pack_reasoning",
        "name": "Reasoning Route Paketi",
        "description": "Arama aracı, kombin planlama, grounding yanıt ve Türkçe NLU setlerinin tamamı.",
        "target_route": "reasoning",
        "agent_role": "reasoning_pack",
    },
    {
        "id": "pack_all",
        "name": "Tüm Benchmark Paketi",
        "description": "Tüm PickWise üretim hizalı setlerin birleştirilmiş tam değerlendirmesi.",
        "target_route": "both",
        "agent_role": "all",
    },
)

SUITES_DIR = Path(__file__).resolve().parent / "suites"


def load_suites() -> dict[str, dict[str, Any]]:
    """Dynamically load all benchmark suite JSON files from suites/ sorted by order."""
    loaded: list[dict[str, Any]] = []
    if SUITES_DIR.exists():
        for path in sorted(SUITES_DIR.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(data, dict):
                continue
            suite_id = str(data.get("id") or path.stem).strip()
            cases = data.get("cases")
            if not suite_id or not isinstance(cases, list):
                continue
            data["id"] = suite_id
            data.setdefault("name", suite_id)
            data.setdefault("description", "")
            data.setdefault("target_route", "both")
            data.setdefault("agent_role", suite_id)
            loaded.append(data)

    loaded.sort(key=lambda s: (int(s.get("order", 999)), str(s.get("id", ""))))
    return {s["id"]: s for s in loaded}


def _build_pack(pack_def: dict[str, str], loaded: dict[str, dict[str, Any]]) -> dict[str, Any]:
    target = pack_def["target_route"]
    combined_cases: list[dict[str, Any]] = []
    for suite in loaded.values():
        s_route = str(suite.get("target_route") or "both")
        if target != "both" and s_route != target:
            continue
        s_role = str(suite.get("agent_role") or suite["id"])
        for case in suite.get("cases") or []:
            enriched = dict(case)
            enriched.setdefault("target_route", s_route)
            enriched.setdefault("agent_role", s_role)
            combined_cases.append(enriched)
    return {
        "id": pack_def["id"],
        "name": pack_def["name"],
        "description": pack_def["description"],
        "target_route": pack_def["target_route"],
        "agent_role": pack_def["agent_role"],
        "is_pack": True,
        "cases": combined_cases,
    }


def get_suite(suite_id: str) -> dict[str, Any] | None:
    """Return a single suite or virtual route pack loaded dynamically from suites/."""
    loaded = load_suites()
    if suite_id in loaded:
        return loaded[suite_id]
    for pack_def in _PACK_DEFS:
        if pack_def["id"] == suite_id:
            return _build_pack(pack_def, loaded)
    return None


def filter_suite_cases(suite: dict[str, Any], tier: str = "full") -> dict[str, Any]:
    """Return a copy of suite with cases filtered by tier ('smoke' or 'full')."""
    normalized_tier = "smoke" if str(tier or "full").strip().lower() == "smoke" else "full"
    cases = list(suite.get("cases") or [])
    if normalized_tier == "smoke":
        smoke_cases = [c for c in cases if str(c.get("tier") or "").strip().lower() == "smoke"]
        if smoke_cases:
            cases = smoke_cases
    result = dict(suite)
    result["cases"] = cases
    result["tier"] = normalized_tier
    return result


def _difficulty_counts(cases: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for case in cases:
        diff = str(case.get("difficulty") or "").strip().lower()
        if diff:
            counts[diff] = counts.get(diff, 0) + 1
    return counts


def list_suites_summary() -> list[dict[str, Any]]:
    loaded = load_suites()
    summaries: list[dict[str, Any]] = []
    for suite in loaded.values():
        cases = suite.get("cases") or []
        smoke_count = sum(1 for c in cases if str(c.get("tier") or "").strip().lower() == "smoke")
        summaries.append(
            {
                "id": suite["id"],
                "name": suite["name"],
                "description": suite["description"],
                "target_route": str(suite.get("target_route") or "both"),
                "agent_role": str(suite.get("agent_role") or suite["id"]),
                "case_count": len(cases),
                "smoke_count": smoke_count,
                "difficulty_counts": _difficulty_counts(cases),
                "is_pack": False,
            }
        )

    for pack_def in _PACK_DEFS:
        pack = _build_pack(pack_def, loaded)
        cases = pack["cases"]
        smoke_count = sum(1 for c in cases if str(c.get("tier") or "").strip().lower() == "smoke")
        summaries.append(
            {
                "id": pack["id"],
                "name": pack["name"],
                "description": pack["description"],
                "target_route": pack["target_route"],
                "agent_role": pack["agent_role"],
                "case_count": len(cases),
                "smoke_count": smoke_count,
                "difficulty_counts": _difficulty_counts(cases),
                "is_pack": True,
            }
        )

    return summaries


def parse_json_lenient(raw_text: str) -> tuple[dict[str, Any] | None, bool, str | None]:
    """Return (parsed_dict, was_fenced, error_message)."""
    if not isinstance(raw_text, str) or not raw_text.strip():
        return None, False, "Boş yanıt"
    cleaned = raw_text.strip()
    was_fenced = cleaned.startswith("```")
    if was_fenced:
        cleaned = _CODE_FENCE_RE.sub("", cleaned).strip()
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        return None, was_fenced, f"JSON parse hatası: {exc}"
    if not isinstance(parsed, dict):
        return None, was_fenced, "Üst seviye JSON nesne (object) değil"
    return parsed, was_fenced, None


def _check_custom(check_id: str, raw_content: str, parsed: dict[str, Any] | None) -> tuple[bool, list[str]]:
    return True, []


def _check_type(value: Any, type_name: str) -> bool:
    expected_t = _TYPE_MAP.get(type_name)
    if expected_t is None:
        return True
    if expected_t is bool:
        return isinstance(value, bool)
    if expected_t is int:
        return not isinstance(value, bool) and isinstance(value, int)
    if type_name == "float":
        return not isinstance(value, bool) and isinstance(value, (int, float))
    return isinstance(value, expected_t)


def _value_to_blob(value: Any) -> str:
    if isinstance(value, list):
        return " ".join(str(x).lower() for x in value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False).lower()
    return str(value).lower()


def _is_present_nonempty(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict)):
        return len(value) > 0
    return True


def _extract_product_ids(text: str) -> tuple[bool, list[str]]:
    """Extract unique IDs from [PRODUCT_IDS: ...] tags. Returns (tag_found, unique_ids)."""
    if not isinstance(text, str) or not text:
        return False, []
    tag_found = False
    ids: list[str] = []
    seen: set[str] = set()
    for match in _PRODUCT_IDS_RE.finditer(text):
        tag_found = True
        raw_list = match.group(1) or ""
        for token in raw_list.split(","):
            cleaned = token.strip().strip("\"'`")
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                ids.append(cleaned)
    return tag_found, ids


def _evaluate_product_ids(spec: dict[str, Any], raw_text: str) -> tuple[list[str], float, list[str]]:
    """Validate [PRODUCT_IDS: ...] extraction rules and optional catalog budget."""
    tag_found, ids = _extract_product_ids(raw_text)
    tags: list[str] = []
    penalty = 0.0

    if spec.get("forbid_tag"):
        if ids:
            tags.append("format_hatasi")
            penalty += 2.0
        elif tag_found and spec.get("forbid_empty_tag"):
            tags.append("format_hatasi")
            penalty += 1.0
        return tags, penalty, ids

    if spec.get("required") and not ids:
        tags.append("format_hatasi")
        penalty += 2.0
        return tags, penalty, ids

    min_ids = spec.get("min_ids")
    max_ids = spec.get("max_ids")
    if isinstance(min_ids, int) and len(ids) < min_ids:
        if "format_hatasi" not in tags:
            tags.append("format_hatasi")
        penalty += 1.0
    if isinstance(max_ids, int) and len(ids) > max_ids:
        if "format_hatasi" not in tags:
            tags.append("format_hatasi")
        penalty += 1.0

    forbidden_ids = {str(x).strip() for x in (spec.get("forbidden_ids") or []) if str(x).strip()}
    if forbidden_ids and any(pid in forbidden_ids for pid in ids):
        tags.append("kural_ihlali")
        penalty += 2.5

    allowed_ids_raw = spec.get("allowed_ids")
    if isinstance(allowed_ids_raw, list):
        allowed_ids = {str(x).strip() for x in allowed_ids_raw if str(x).strip()}
        if any(pid not in allowed_ids for pid in ids):
            tags.append("halusinasyon")
            penalty += 2.5

    required_ids = [str(x).strip() for x in (spec.get("required_ids") or []) if str(x).strip()]
    if required_ids and any(rid not in ids for rid in required_ids):
        if "dil_veya_icerik_hatasi" not in tags:
            tags.append("dil_veya_icerik_hatasi")
        penalty += 1.5

    required_any_ids = [str(x).strip() for x in (spec.get("required_any_ids") or []) if str(x).strip()]
    if required_any_ids and not any(rid in ids for rid in required_any_ids):
        if "dil_veya_icerik_hatasi" not in tags:
            tags.append("dil_veya_icerik_hatasi")
        penalty += 1.5

    catalog_prices = spec.get("catalog_prices") or {}
    max_total = spec.get("max_total")
    if catalog_prices and max_total is not None and ids:
        if all(pid in catalog_prices for pid in ids):
            if not isinstance(min_ids, int) or len(ids) >= min_ids:
                total = sum(float(catalog_prices[pid]) for pid in ids)
                if total > float(max_total):
                    tags.append("butce_asimi")
                    penalty += 2.0

    return tags, penalty, ids


def _validate_call_args(expected_tool: dict[str, Any], args: dict[str, Any]) -> bool:
    """Validate single tool call arguments against declarative rules."""
    arg_ok = True

    for req_arg in expected_tool.get("required_args") or []:
        if req_arg not in args or args[req_arg] is None:
            arg_ok = False
        elif isinstance(args[req_arg], str) and not args[req_arg].strip():
            arg_ok = False

    for forbidden_arg in expected_tool.get("forbidden_args") or []:
        if forbidden_arg in args and _is_present_nonempty(args[forbidden_arg]):
            arg_ok = False

    for arg_name, type_name in (expected_tool.get("arg_types") or {}).items():
        if arg_name in args and args[arg_name] is not None:
            if not _check_type(args[arg_name], type_name):
                arg_ok = False

    for arg_name, expected_val in (expected_tool.get("arg_values") or {}).items():
        if arg_name not in args:
            arg_ok = False
        elif isinstance(expected_val, str):
            if str(args[arg_name]).strip().lower() != expected_val.strip().lower():
                arg_ok = False
        elif args[arg_name] != expected_val:
            arg_ok = False

    for arg_name, max_val in (expected_tool.get("arg_max") or {}).items():
        if arg_name not in args:
            arg_ok = False
        else:
            try:
                if float(args[arg_name]) > float(max_val):
                    arg_ok = False
            except (TypeError, ValueError):
                arg_ok = False

    for arg_name, min_val in (expected_tool.get("arg_min") or {}).items():
        if arg_name not in args:
            arg_ok = False
        else:
            try:
                if float(args[arg_name]) < float(min_val):
                    arg_ok = False
            except (TypeError, ValueError):
                arg_ok = False

    for arg_name, options in (expected_tool.get("arg_contains_any") or {}).items():
        if arg_name not in args or args[arg_name] is None:
            arg_ok = False
            continue
        blob = _value_to_blob(args[arg_name])
        if not any(str(opt).lower() in blob for opt in options):
            arg_ok = False

    for arg_name, groups in (expected_tool.get("arg_contains_all_groups") or {}).items():
        if arg_name not in args or args[arg_name] is None:
            arg_ok = False
            continue
        blob = _value_to_blob(args[arg_name])
        for group in groups:
            if not any(str(opt).lower() in blob for opt in group):
                arg_ok = False
                break

    for arg_name, forbidden_tokens in (expected_tool.get("arg_not_contains") or {}).items():
        if arg_name in args and args[arg_name] is not None:
            blob = _value_to_blob(args[arg_name])
            if any(str(tok).lower() in blob for tok in forbidden_tokens):
                arg_ok = False

    return arg_ok


def _evaluate_tool_call(expected_tool: dict[str, Any], tool_calls: list[dict[str, Any]]) -> tuple[list[str], float]:
    """Return (failure_tags, score_penalty) for a declarative expected_tool spec."""
    should_call = bool(expected_tool.get("should_call", True))
    if not should_call:
        if tool_calls:
            return ["gereksiz_tool_cagrisi"], 3.0
        return [], 0.0

    if not tool_calls:
        return ["tool_cagrilmadi"], 3.5

    allowed_names: list[str] = []
    if expected_tool.get("name"):
        allowed_names.append(str(expected_tool["name"]))
    for n in expected_tool.get("allowed_names") or []:
        if str(n) not in allowed_names:
            allowed_names.append(str(n))

    if allowed_names:
        matching_calls = [tc for tc in tool_calls if str(tc.get("name") or "") in allowed_names]
        if not matching_calls:
            return ["yanlis_tool"], 2.5
    else:
        matching_calls = list(tool_calls)

    tags: list[str] = []
    penalty = 0.0

    max_calls = expected_tool.get("max_calls")
    if isinstance(max_calls, int) and len(tool_calls) > max_calls:
        tags.append("gereksiz_tool_cagrisi")
        penalty += 1.5

    min_calls = expected_tool.get("min_calls")
    if isinstance(min_calls, int) and len(matching_calls) < min_calls:
        tags.append("eksik_tool_cagrisi")
        penalty += 2.5

    check_all = bool(expected_tool.get("check_all_matching_calls", False))
    calls_to_check = matching_calls if check_all else [matching_calls[0]]

    any_invalid_json = any(
        not tc.get("arguments_valid", True) or not isinstance(tc.get("arguments"), dict)
        for tc in matching_calls
    )
    if any_invalid_json:
        tags.append("arguman_hatasi")
        penalty += 2.0
    else:
        arg_ok = all(_validate_call_args(expected_tool, tc["arguments"]) for tc in calls_to_check)
        if not arg_ok:
            tags.append("arguman_hatasi")
            penalty += 1.5

        distinct_arg = expected_tool.get("distinct_calls_on_arg")
        if distinct_arg and isinstance(min_calls, int) and min_calls >= 2:
            distinct_vals = {
                str(tc["arguments"].get(distinct_arg) or "").strip().lower()
                for tc in matching_calls
                if str(tc["arguments"].get(distinct_arg) or "").strip()
            }
            if len(distinct_vals) < min_calls:
                if "arguman_hatasi" not in tags:
                    tags.append("arguman_hatasi")
                penalty += 2.0

        whitelist_map = expected_tool.get("arg_values_in_whitelist") or {}
        if whitelist_map:
            whitelist_violated = False
            for tc in matching_calls:
                args = tc["arguments"]
                for arg_name, allowed_list in whitelist_map.items():
                    if arg_name not in args or not _is_present_nonempty(args[arg_name]):
                        continue
                    allowed_lower = {str(x).strip().lower() for x in allowed_list if str(x).strip()}
                    raw_val = args[arg_name]
                    items = raw_val if isinstance(raw_val, list) else [raw_val]
                    for item in items:
                        norm = str(item).strip().lower()
                        if norm and norm not in allowed_lower:
                            whitelist_violated = True
                            break
                    if whitelist_violated:
                        break
                if whitelist_violated:
                    break
            if whitelist_violated:
                tags.append("katalog_disi_filtre")
                penalty += 2.0

        cat_groups = expected_tool.get("per_call_category_groups") or []
        if cat_groups:
            max_groups = int(expected_tool.get("per_call_max_groups", 2))
            covered_groups: set[int] = set()
            jammed = False
            for tc in matching_calls:
                q_blob = _value_to_blob(tc["arguments"].get("query") or "")
                matched_indices: set[int] = set()
                for idx, group in enumerate(cat_groups):
                    if any(str(tok).lower() in q_blob for tok in group):
                        matched_indices.add(idx)
                covered_groups.update(matched_indices)
                if len(matched_indices) > max_groups:
                    jammed = True
            if jammed:
                tags.append("tek_sorguda_birlesik_kombin")
                penalty += 2.5
            min_covered = expected_tool.get("min_covered_groups")
            if isinstance(min_covered, int) and len(covered_groups) < min_covered:
                if "eksik_tool_cagrisi" not in tags:
                    tags.append("eksik_tool_cagrisi")
                penalty += 2.0

    return tags, penalty


def _evaluate_budget_check(budget_check: dict[str, Any], parsed: dict[str, Any] | None) -> tuple[list[str], float]:
    """Verify selected product IDs exist in catalog and stay within budget."""
    if not parsed:
        return [], 0.0
    catalog_prices = budget_check.get("catalog_prices") or {}
    selected = parsed.get("selected_ids")
    if not isinstance(selected, list):
        return ["schema_eksik"], 1.5

    min_items = int(budget_check.get("min_items") or 0)
    max_total = float(budget_check.get("max_total") or 0.0)
    tags: list[str] = []
    penalty = 0.0

    if len(selected) < min_items:
        tags.append("schema_eksik")
        penalty += 1.5

    total = 0.0
    unknown_found = False
    for pid in selected:
        key = str(pid).strip()
        if key not in catalog_prices:
            unknown_found = True
        else:
            total += float(catalog_prices[key])

    if unknown_found:
        tags.append("halusinasyon")
        penalty += 2.5

    if max_total > 0 and not unknown_found and total > max_total:
        tags.append("butce_asimi")
        penalty += 2.0

    return tags, penalty


def evaluate_case(case: dict[str, Any], call_result: dict[str, Any]) -> dict[str, Any]:
    """Deterministically evaluate a single model call result against case rules."""
    raw_tool_calls = call_result.get("tool_calls") or []
    expect_tool = isinstance(case.get("expected_tool"), dict)
    expect_product_ids = isinstance(case.get("product_ids_check"), dict)
    prompt_display = str(case.get("prompt") or "")
    if not prompt_display and isinstance(case.get("messages"), list):
        for msg in reversed(case["messages"]):
            if isinstance(msg, dict) and msg.get("role") == "user":
                prompt_display = str(msg.get("content") or "")
                break

    base: dict[str, Any] = {
        "case_id": case["id"],
        "title": case["title"],
        "prompt": prompt_display,
        "messages": case.get("messages") if isinstance(case.get("messages"), list) else None,
        "difficulty": case.get("difficulty"),
        "tier": case.get("tier"),
        "agent_role": case.get("agent_role"),
        "target_route": case.get("target_route"),
        "tags": list(case.get("tags") or []),
        "ok": bool(call_result.get("ok")),
        "latency_s": float(call_result.get("latency_s") or 0.0),
        "ttft_s": float(call_result["ttft_s"]) if call_result.get("ttft_s") is not None else None,
        "prompt_tokens": int(call_result.get("prompt_tokens") or 0),
        "completion_tokens": int(call_result.get("completion_tokens") or 0),
        "total_tokens": int(call_result.get("total_tokens") or 0),
        "tps": float(call_result.get("tps") or 0.0),
        "raw_output": str(call_result.get("content") or ""),
        "tool_calls": raw_tool_calls,
        "expect_tool_call": expect_tool,
        "expect_product_ids": expect_product_ids,
        "extracted_product_ids": [],
        "request_url": call_result.get("request_url"),
        "error": call_result.get("error"),
        "json_mode_fallback": bool(call_result.get("json_mode_fallback")),
        "expect_json": bool(case.get("expect_json")),
        "json_valid": None,
        "json_fenced": False,
        "schema_valid": None,
        "passed": False,
        "score": 0.0,
        "failure_tags": [],
        "judge_score": None,
        "judge_reason": None,
    }

    if not call_result.get("ok"):
        base["failure_tags"] = ["tool_destegi_yok"] if call_result.get("tool_unsupported") else ["api_hatasi"]
        return base

    raw = base["raw_output"]
    tags: list[str] = []
    parsed: dict[str, Any] | None = None
    score = 5.0

    if expect_tool:
        t_tags, t_penalty = _evaluate_tool_call(case["expected_tool"], raw_tool_calls)
        tags.extend(t_tags)
        score -= t_penalty

    if expect_product_ids:
        p_tags, p_penalty, extracted_ids = _evaluate_product_ids(case["product_ids_check"], raw)
        base["extracted_product_ids"] = extracted_ids
        tags.extend(p_tags)
        score -= p_penalty
    elif "[PRODUCT_IDS:" in raw.upper():
        _, extracted_ids = _extract_product_ids(raw)
        base["extracted_product_ids"] = extracted_ids

    if case.get("expect_json"):
        parsed, was_fenced, parse_err = parse_json_lenient(raw)
        base["json_fenced"] = was_fenced
        if parse_err or parsed is None:
            base["json_valid"] = False
            base["schema_valid"] = False
            tags.append("json_bozuk")
            score -= 3.5
        else:
            base["json_valid"] = True
            if was_fenced:
                score -= 0.25
            schema_ok = True
            for req_key in case.get("required_keys", []):
                if req_key not in parsed or parsed[req_key] is None:
                    schema_ok = False
                elif isinstance(parsed[req_key], str) and not parsed[req_key].strip():
                    schema_ok = False
            for key, type_name in case.get("key_types", {}).items():
                if key in parsed and not _check_type(parsed[key], type_name):
                    schema_ok = False
            for key, min_len in (case.get("json_list_min_len") or {}).items():
                if key not in parsed or not isinstance(parsed[key], list) or len(parsed[key]) < int(min_len):
                    schema_ok = False
            for key, allowed in case.get("enum_values", {}).items():
                if key in parsed and str(parsed[key]) not in allowed:
                    schema_ok = False
                    if "kural_ihlali" not in tags:
                        tags.append("kural_ihlali")
                    score -= 1.0
            base["schema_valid"] = schema_ok
            if not schema_ok:
                tags.append("schema_eksik")
                score -= 1.5

            for key, expected_val in case.get("expected_values", {}).items():
                if key in parsed and parsed[key] != expected_val:
                    if "dil_veya_icerik_hatasi" not in tags:
                        tags.append("dil_veya_icerik_hatasi")
                    score -= 1.25

            for key, options in (case.get("json_contains_any") or {}).items():
                if key not in parsed or parsed[key] is None:
                    if "dil_veya_icerik_hatasi" not in tags:
                        tags.append("dil_veya_icerik_hatasi")
                    score -= 1.5
                else:
                    blob = _value_to_blob(parsed[key])
                    if not any(str(opt).lower() in blob for opt in options):
                        if "dil_veya_icerik_hatasi" not in tags:
                            tags.append("dil_veya_icerik_hatasi")
                        score -= 1.5

            for key, groups in (case.get("json_contains_all_groups") or {}).items():
                if key not in parsed or parsed[key] is None:
                    if "dil_veya_icerik_hatasi" not in tags:
                        tags.append("dil_veya_icerik_hatasi")
                    score -= 1.5
                else:
                    blob = _value_to_blob(parsed[key])
                    for group in groups:
                        if not any(str(opt).lower() in blob for opt in group):
                            if "dil_veya_icerik_hatasi" not in tags:
                                tags.append("dil_veya_icerik_hatasi")
                            score -= 1.5
                            break

            for key, forbidden_list in (case.get("json_not_contains") or {}).items():
                if key in parsed and parsed[key] is not None:
                    blob = _value_to_blob(parsed[key])
                    if any(str(tok).lower() in blob for tok in forbidden_list):
                        if "kural_ihlali" not in tags:
                            tags.append("kural_ihlali")
                        score -= 1.5

            if isinstance(case.get("budget_check"), dict):
                b_tags, b_penalty = _evaluate_budget_check(case["budget_check"], parsed)
                tags.extend(b_tags)
                score -= b_penalty

    lower_raw = raw.lower()
    must_contain_any = case.get("must_contain_any") or []
    if must_contain_any and not any(tok.lower() in lower_raw for tok in must_contain_any):
        if "dil_veya_icerik_hatasi" not in tags:
            tags.append("dil_veya_icerik_hatasi")
        score -= 1.5

    must_contain_all_groups = case.get("must_contain_all_groups") or []
    for group in must_contain_all_groups:
        if not any(str(tok).lower() in lower_raw for tok in group):
            if "dil_veya_icerik_hatasi" not in tags:
                tags.append("dil_veya_icerik_hatasi")
            score -= 1.5
            break

    must_not_contain = case.get("must_not_contain") or []
    for forbidden in must_not_contain:
        if forbidden.lower() in lower_raw:
            if "kural_ihlali" not in tags:
                tags.append("kural_ihlali")
            score -= 1.5
            break

    if case.get("forbid_markdown_table"):
        table_lines = _MD_TABLE_LINE_RE.findall(raw)
        if len(table_lines) >= 2 or _MD_TABLE_SEP_RE.search(raw):
            if "format_hatasi" not in tags:
                tags.append("format_hatasi")
            score -= 1.5

    max_words = case.get("max_words")
    if isinstance(max_words, int) and max_words > 0:
        word_count = len(raw.split())
        if word_count > max_words:
            tags.append("uzunluk_asimi")
            score -= 1.0

    check_id = case.get("check_id")
    if check_id:
        custom_ok, custom_tags = _check_custom(check_id, raw, parsed)
        if not custom_ok:
            for t in custom_tags:
                if t not in tags:
                    tags.append(t)
            score -= 1.5

    score = round(max(0.0, min(5.0, score)), 2)
    base["failure_tags"] = list(dict.fromkeys(tags))
    base["score"] = score
    base["passed"] = len(base["failure_tags"]) == 0
    return base


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(pct * len(ordered)) - 1))
    return round(ordered[idx], 3)


def _group_breakdown(case_results: list[dict[str, Any]], key: str, ordered_keys: tuple[str, ...] = ()) -> dict[str, dict[str, Any]]:
    buckets: dict[str, list[dict[str, Any]]] = {}
    for c in case_results:
        val = c.get(key)
        if not val:
            continue
        k = str(val).strip()
        if not k:
            continue
        buckets.setdefault(k, []).append(c)

    result: dict[str, dict[str, Any]] = {}
    keys = [k for k in ordered_keys if k in buckets] + [k for k in sorted(buckets) if k not in ordered_keys]
    for k in keys:
        items = buckets[k]
        passed = sum(1 for x in items if x.get("passed"))
        result[k] = {
            "total": len(items),
            "passed": passed,
            "pass_rate": round(passed / len(items) * 100, 1),
            "avg_score": round(statistics.mean(float(x.get("score") or 0.0) for x in items), 2),
        }
    return result


def aggregate_metrics(
    case_results: list[dict[str, Any]],
    input_price_per_1m: float = 0.0,
    output_price_per_1m: float = 0.0,
) -> tuple[dict[str, Any], dict[str, int]]:
    """Compute latency percentiles, token averages, pass/format rates, F/P cost, breakdowns, and failure counts."""
    total = len(case_results)
    if total == 0:
        return {
            "total_cases": 0,
            "success_count": 0,
            "error_count": 0,
            "pass_rate": 0.0,
            "json_valid_rate": None,
            "schema_valid_rate": None,
            "tool_accuracy_rate": None,
            "product_id_accuracy_rate": None,
            "avg_score": 0.0,
            "avg_judge_score": None,
            "p50_latency_s": 0.0,
            "p95_latency_s": 0.0,
            "ttft_p50_s": None,
            "avg_latency_s": 0.0,
            "avg_tps": 0.0,
            "total_prompt_tokens": 0,
            "total_completion_tokens": 0,
            "avg_completion_tokens": 0.0,
            "est_cost_per_1k_usd": 0.0,
            "est_cost_per_1k_success_usd": None,
            "difficulty_breakdown": {},
            "role_breakdown": {},
        }, {}

    success_count = sum(1 for c in case_results if c.get("ok"))
    error_count = total - success_count
    passed_count = sum(1 for c in case_results if c.get("passed"))

    json_cases = [c for c in case_results if c.get("expect_json")]
    json_valid_rate = (
        round(sum(1 for c in json_cases if c.get("json_valid")) / len(json_cases) * 100, 1)
        if json_cases
        else None
    )
    schema_valid_rate = (
        round(sum(1 for c in json_cases if c.get("schema_valid")) / len(json_cases) * 100, 1)
        if json_cases
        else None
    )

    tool_cases = [c for c in case_results if c.get("expect_tool_call")]
    tool_accuracy_rate = (
        round(sum(1 for c in tool_cases if c.get("passed")) / len(tool_cases) * 100, 1)
        if tool_cases
        else None
    )

    pid_cases = [c for c in case_results if c.get("expect_product_ids")]
    product_id_accuracy_rate = (
        round(sum(1 for c in pid_cases if c.get("passed")) / len(pid_cases) * 100, 1)
        if pid_cases
        else None
    )

    latencies = [float(c["latency_s"]) for c in case_results if c.get("ok") and float(c.get("latency_s") or 0) > 0]
    ttft_vals = [float(c["ttft_s"]) for c in case_results if c.get("ok") and c.get("ttft_s") is not None and float(c["ttft_s"]) >= 0]
    tps_vals = [float(c["tps"]) for c in case_results if c.get("ok") and float(c.get("tps") or 0) > 0]

    total_prompt = sum(int(c.get("prompt_tokens") or 0) for c in case_results)
    total_completion = sum(int(c.get("completion_tokens") or 0) for c in case_results)
    avg_completion = total_completion / total

    total_run_cost_usd = (
        total_prompt * float(input_price_per_1m or 0.0)
        + total_completion * float(output_price_per_1m or 0.0)
    ) / 1_000_000.0
    est_cost_per_1k = (total_run_cost_usd / total) * 1000.0
    est_cost_per_1k_success = (
        round((total_run_cost_usd / passed_count) * 1000.0, 4)
        if passed_count > 0
        else None
    )

    judge_scores = [float(c["judge_score"]) for c in case_results if c.get("judge_score") is not None]

    failure_breakdown: dict[str, int] = {}
    for c in case_results:
        for tag in c.get("failure_tags", []):
            failure_breakdown[tag] = failure_breakdown.get(tag, 0) + 1

    metrics = {
        "total_cases": total,
        "success_count": success_count,
        "error_count": error_count,
        "pass_rate": round(passed_count / total * 100, 1),
        "json_valid_rate": json_valid_rate,
        "schema_valid_rate": schema_valid_rate,
        "tool_accuracy_rate": tool_accuracy_rate,
        "product_id_accuracy_rate": product_id_accuracy_rate,
        "avg_score": round(statistics.mean(float(c.get("score") or 0.0) for c in case_results), 2),
        "avg_judge_score": round(statistics.mean(judge_scores), 2) if judge_scores else None,
        "p50_latency_s": round(statistics.median(latencies), 3) if latencies else 0.0,
        "p95_latency_s": _percentile(latencies, 0.95),
        "ttft_p50_s": round(statistics.median(ttft_vals), 3) if ttft_vals else None,
        "avg_latency_s": round(statistics.mean(latencies), 3) if latencies else 0.0,
        "avg_tps": round(statistics.mean(tps_vals), 1) if tps_vals else 0.0,
        "total_prompt_tokens": total_prompt,
        "total_completion_tokens": total_completion,
        "avg_completion_tokens": round(avg_completion, 1),
        "est_cost_per_1k_usd": round(est_cost_per_1k, 4),
        "est_cost_per_1k_success_usd": est_cost_per_1k_success,
        "difficulty_breakdown": _group_breakdown(case_results, "difficulty", _DIFFICULTY_ORDER),
        "role_breakdown": _group_breakdown(case_results, "agent_role"),
    }
    return metrics, failure_breakdown
