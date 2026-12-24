"""Unit tests for llm_benchmark store, evaluators, metrics aggregation, and provider status."""

from __future__ import annotations

import collections
import csv
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

BENCH_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BENCH_DIR.parent.parent
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

from catalog import parse_online_specs, resolve_openrouter_id
from providers import get_provider_statuses
from runner import run_benchmark
from store import BenchmarkStore
from suites import aggregate_metrics, evaluate_case, filter_suite_cases, get_suite, list_suites_summary, load_suites


class TestBenchmarkStore(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = BenchmarkStore(Path(self._tmp.name))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_models_upsert_list_delete(self) -> None:
        saved = self.store.upsert_model(
            {
                "provider": "openrouter",
                "model_id": "liquid/lfm-3-1.7b:free",
                "label": "LFM 1.7B",
                "input_price_per_1m": 0.0,
                "output_price_per_1m": 0.0,
                "last_ping_ok": True,
                "last_ping_latency_s": 0.42,
            }
        )
        self.assertEqual(saved["id"], "openrouter::liquid/lfm-3-1.7b:free")
        self.assertEqual(len(self.store.list_models()), 1)

        # Update existing record
        updated = self.store.upsert_model(
            {
                "provider": "openrouter",
                "model_id": "liquid/lfm-3-1.7b:free",
                "label": "LFM 1.7B Free",
                "last_ping_latency_s": 0.35,
            }
        )
        self.assertEqual(len(self.store.list_models()), 1)
        self.assertEqual(updated["label"], "LFM 1.7B Free")
        self.assertEqual(updated["last_ping_latency_s"], 0.35)

        self.assertTrue(self.store.delete_model(saved["id"]))
        self.assertEqual(self.store.list_models(), [])
        self.assertFalse(self.store.delete_model(saved["id"]))

    def test_results_append_filter_delete(self) -> None:
        r1 = self.store.append_result(
            {
                "model_entry_id": "openrouter::a",
                "provider": "openrouter",
                "model_id": "a",
                "label": "A",
                "suite_id": "json_schema",
                "suite_name": "JSON & Şema Uyumu",
                "metrics": {"pass_rate": 100.0},
                "failure_breakdown": {},
                "cases": [],
            }
        )
        r2 = self.store.append_result(
            {
                "model_entry_id": "groq::b",
                "provider": "groq",
                "model_id": "b",
                "label": "B",
                "suite_id": "speed_fp",
                "suite_name": "Hız, Token & F/P Stres",
                "metrics": {"pass_rate": 75.0},
                "failure_breakdown": {"uzunluk_asimi": 1},
                "cases": [],
            }
        )
        self.assertEqual(len(self.store.list_results()), 2)
        self.assertEqual(len(self.store.list_results(suite_id="json_schema")), 1)
        self.assertEqual(self.store.list_results(suite_id="speed_fp")[0]["run_id"], r2["run_id"])
        self.assertTrue(self.store.delete_result(r1["run_id"]))
        self.assertEqual(len(self.store.list_results()), 1)


class TestProviderStatuses(unittest.TestCase):
    def test_does_not_leak_secret_values(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / ".env"
            secret = "sk-super-secret-value-999"
            env_path.write_text(
                f"OPENROUTER_API_KEY={secret}\nGROQ_API_KEY=\nDEEPSEEK_API_KEY=\nGOOGLE_API_KEY=\nNVIDIA_API_KEY=\n",
                encoding="utf-8",
            )
            statuses = get_provider_statuses(env_path)
            by_key = {s["key"]: s for s in statuses}
            self.assertTrue(by_key["openrouter"]["configured"])
            self.assertFalse(by_key["groq"]["configured"])
            self.assertNotIn(secret, str(statuses))


class TestEvaluationAndMetrics(unittest.TestCase):
    def test_evaluate_json_valid_fenced_invalid_and_missing_keys(self) -> None:
        case = {
            "id": "c1",
            "title": "JSON Case",
            "prompt": "Return json",
            "expect_json": True,
            "required_keys": ["is_correct", "fix"],
            "key_types": {"is_correct": "bool", "fix": "str"},
            "expected_values": {"is_correct": False},
        }

        ok_res = evaluate_case(
            case,
            {"ok": True, "content": '{"is_correct": false, "fix": "She goes."}', "latency_s": 0.5, "prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70, "tps": 40.0},
        )
        self.assertTrue(ok_res["passed"])
        self.assertTrue(ok_res["json_valid"])
        self.assertTrue(ok_res["schema_valid"])
        self.assertFalse(ok_res["json_fenced"])
        self.assertEqual(ok_res["score"], 5.0)

        fenced_res = evaluate_case(
            case,
            {"ok": True, "content": '```json\n{"is_correct": false, "fix": "She goes."}\n```', "latency_s": 0.6, "prompt_tokens": 50, "completion_tokens": 25, "total_tokens": 75, "tps": 41.7},
        )
        self.assertTrue(fenced_res["passed"])
        self.assertTrue(fenced_res["json_fenced"])
        self.assertEqual(fenced_res["score"], 4.75)

        missing_key_res = evaluate_case(
            case,
            {"ok": True, "content": '{"is_correct": false}', "latency_s": 0.7, "prompt_tokens": 50, "completion_tokens": 10, "total_tokens": 60, "tps": 14.3},
        )
        self.assertFalse(missing_key_res["passed"])
        self.assertTrue(missing_key_res["json_valid"])
        self.assertFalse(missing_key_res["schema_valid"])
        self.assertIn("schema_eksik", missing_key_res["failure_tags"])

        broken_res = evaluate_case(
            case,
            {"ok": True, "content": "not json", "latency_s": 0.8, "prompt_tokens": 50, "completion_tokens": 5, "total_tokens": 55, "tps": 6.2},
        )
        self.assertFalse(broken_res["passed"])
        self.assertFalse(broken_res["json_valid"])
        self.assertIn("json_bozuk", broken_res["failure_tags"])

        api_err_res = evaluate_case(
            case,
            {"ok": False, "content": "", "latency_s": 1.2, "error": "429 rate limit"},
        )
        self.assertFalse(api_err_res["passed"])
        self.assertEqual(api_err_res["failure_tags"], ["api_hatasi"])

    def test_evaluate_rules_and_aggregate_metrics(self) -> None:
        rule_case = {
            "id": "r1",
            "title": "Rule Case",
            "prompt": "Paraphrase without important",
            "expect_json": False,
            "must_not_contain": ["important"],
            "max_words": 5,
        }
        fail_rule = evaluate_case(
            rule_case,
            {"ok": True, "content": "Teachers are very important for learning success.", "latency_s": 1.0, "prompt_tokens": 100, "completion_tokens": 40, "total_tokens": 140, "tps": 40.0},
        )
        self.assertIn("kural_ihlali", fail_rule["failure_tags"])
        self.assertIn("uzunluk_asimi", fail_rule["failure_tags"])

        pass_rule = evaluate_case(
            rule_case,
            {"ok": True, "content": "Educators matter greatly.", "latency_s": 0.4, "prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120, "tps": 50.0},
        )
        self.assertTrue(pass_rule["passed"])

        metrics, breakdown = aggregate_metrics(
            [fail_rule, pass_rule],
            input_price_per_1m=1.0,
            output_price_per_1m=2.0,
        )
        self.assertEqual(metrics["total_cases"], 2)
        self.assertEqual(metrics["pass_rate"], 50.0)
        self.assertEqual(metrics["p50_latency_s"], 0.7)
        self.assertEqual(metrics["p95_latency_s"], 1.0)
        self.assertEqual(metrics["avg_tps"], 45.0)
        self.assertEqual(metrics["avg_completion_tokens"], 30.0)
        # Avg 100 in ($1/1M) + 30 out ($2/1M) = 0.00016 per req = 0.16 per 1k req
        self.assertAlmostEqual(metrics["est_cost_per_1k_usd"], 0.16, places=4)
        self.assertEqual(breakdown, {"kural_ihlali": 1, "uzunluk_asimi": 1})


class TestOnlineCatalog(unittest.TestCase):
    def test_resolve_openrouter_id_variants(self) -> None:
        catalog = [
            {"id": "deepseek/deepseek-chat", "name": "DeepSeek V3"},
            {"id": "deepseek/deepseek-r1", "name": "DeepSeek R1"},
            {"id": "meta-llama/llama-3.1-8b-instruct", "name": "Llama 3.1 8B"},
            {"id": "google/gemma-4-26b-a4b-it:free", "name": "Gemma 4 26B"},
        ]
        mid, entry = resolve_openrouter_id("deepseek", "deepseek-chat", catalog)
        self.assertEqual(mid, "deepseek/deepseek-chat")
        self.assertIsNotNone(entry)

        mid, entry = resolve_openrouter_id("deepseek", "deepseek-reasoner", catalog)
        self.assertEqual(mid, "deepseek/deepseek-r1")
        self.assertIsNotNone(entry)

        mid, entry = resolve_openrouter_id("nvidia", "meta/llama-3.1-8b-instruct", catalog)
        self.assertEqual(mid, "meta-llama/llama-3.1-8b-instruct")
        self.assertIsNotNone(entry)

        mid, entry = resolve_openrouter_id("openrouter", "google/gemma-4-26b-a4b-it:free", catalog)
        self.assertEqual(mid, "google/gemma-4-26b-a4b-it:free")
        self.assertIsNotNone(entry)

    def test_parse_online_specs_metrics_and_pricing(self) -> None:
        cat_entry = {
            "id": "deepseek/deepseek-chat",
            "name": "DeepSeek V3",
            "description": "Fast general-purpose model.",
            "context_length": 163840,
            "top_provider": {"max_completion_tokens": 8192},
            "architecture": {
                "modality": "text->text",
                "input_modalities": ["text"],
                "output_modalities": ["text"],
                "tokenizer": "DeepSeek",
            },
            "pricing": {"prompt": "0.0000003", "completion": "0.0000012"},
            "supported_parameters": ["tools", "structured_outputs", "max_tokens"],
        }
        endpoints_payload = {
            "data": {
                "name": "DeepSeek V3",
                "endpoints": [
                    {
                        "provider_name": "DeepSeek",
                        "quantization": "fp8",
                        "context_length": 163840,
                        "latency_last_30m": {"p50": 420.5, "p90": 950.0},
                        "throughput_last_30m": {"p50": 54.2},
                        "uptime_last_30m": 0.995,
                        "pricing": {"prompt": "0.0000003", "completion": "0.0000012"},
                    }
                ],
            }
        }
        specs = parse_online_specs(
            "deepseek/deepseek-chat",
            cat_entry,
            endpoints_payload,
            "https://openrouter.ai/api/v1/models/deepseek/deepseek-chat/endpoints",
        )
        self.assertEqual(specs["context_length"], 163840)
        self.assertEqual(specs["max_completion_tokens"], 8192)
        self.assertEqual(specs["latency_p50_ms"], 420.5)
        self.assertEqual(specs["throughput_p50_tps"], 54.2)
        self.assertEqual(specs["uptime_pct"], 99.5)
        self.assertAlmostEqual(specs["pricing_prompt_per_1m"], 0.3, places=4)
        self.assertAlmostEqual(specs["pricing_completion_per_1m"], 1.2, places=4)
        self.assertEqual(specs["supported_parameters"], ["tools", "structured_outputs"])
        self.assertEqual(len(specs["providers"]), 1)


class TestPhase1SuitesAndEvaluators(unittest.TestCase):
    def test_load_pickwise_json_suites(self) -> None:
        suites = load_suites()
        expected_ids = {
            "shopping_tool_decisions",
            "search_tool_extraction",
            "outfit_planning",
            "grounding_response",
            "turkish_ecomm_nlu",
            "speed_efficiency",
        }
        self.assertEqual(set(suites.keys()), expected_ids)
        for sid in expected_ids:
            self.assertEqual(len(suites[sid]["cases"]), 16, f"{sid} should have 16 cases")
            smoke = filter_suite_cases(suites[sid], tier="smoke")
            self.assertEqual(len(smoke["cases"]), 5, f"{sid} should have 5 smoke cases")

        pack_fast = get_suite("pack_fast")
        pack_reasoning = get_suite("pack_reasoning")
        pack_all = get_suite("pack_all")
        self.assertIsNotNone(pack_fast)
        self.assertIsNotNone(pack_reasoning)
        self.assertIsNotNone(pack_all)
        self.assertEqual(len(pack_fast["cases"]), 32)
        self.assertEqual(len(pack_reasoning["cases"]), 64)
        self.assertEqual(len(pack_all["cases"]), 96)
        self.assertEqual(len(filter_suite_cases(pack_all, tier="smoke")["cases"]), 30)

        summaries = list_suites_summary()
        self.assertEqual(len(summaries), 9)
        pack_ids = {s["id"] for s in summaries if s["is_pack"]}
        self.assertEqual(pack_ids, {"pack_fast", "pack_reasoning", "pack_all"})

    def test_tool_calling_evaluator(self) -> None:
        search_case = {
            "id": "tc1",
            "title": "Search",
            "prompt": "2000 TL altı siyah M beden erkek kaban",
            "expected_tool": {
                "should_call": True,
                "name": "search_catalog",
                "required_args": ["gender", "size", "max_price"],
                "arg_types": {"gender": "str", "colors": "list", "max_price": "float"},
                "arg_values": {"gender": "men", "size": "M"},
                "arg_max": {"max_price": 2000},
                "arg_contains_any": {"colors": ["black", "siyah"]},
            },
        }
        ok_res = evaluate_case(
            search_case,
            {
                "ok": True,
                "latency_s": 0.9,
                "ttft_s": 0.35,
                "tool_calls": [
                    {
                        "name": "search_catalog",
                        "arguments": {"gender": "men", "size": "M", "max_price": 1800, "colors": ["black"]},
                        "arguments_valid": True,
                    }
                ],
            },
        )
        self.assertTrue(ok_res["passed"])
        self.assertEqual(ok_res["ttft_s"], 0.35)

        wrong_tool = evaluate_case(
            search_case,
            {"ok": True, "tool_calls": [{"name": "recommend_outfit", "arguments": {}, "arguments_valid": True}]},
        )
        self.assertIn("yanlis_tool", wrong_tool["failure_tags"])

        missing_call = evaluate_case(search_case, {"ok": True, "content": "Buldum!", "tool_calls": []})
        self.assertIn("tool_cagrilmadi", missing_call["failure_tags"])

        bad_args = evaluate_case(
            search_case,
            {
                "ok": True,
                "tool_calls": [
                    {
                        "name": "search_catalog",
                        "arguments": {"gender": "men", "size": "M", "max_price": 2500, "colors": "red"},
                        "arguments_valid": True,
                    }
                ],
            },
        )
        self.assertIn("arguman_hatasi", bad_args["failure_tags"])

        unsupported = evaluate_case(
            search_case,
            {"ok": False, "tool_unsupported": True, "error": "does not support tools"},
        )
        self.assertEqual(unsupported["failure_tags"], ["tool_destegi_yok"])

        no_tool_case = {
            "id": "tc2",
            "title": "Greeting",
            "prompt": "Merhaba",
            "expected_tool": {"should_call": False},
        }
        unnecessary = evaluate_case(
            no_tool_case,
            {"ok": True, "tool_calls": [{"name": "search_catalog", "arguments": {"query": "hi"}, "arguments_valid": True}]},
        )
        self.assertIn("gereksiz_tool_cagrisi", unnecessary["failure_tags"])

    def test_budget_and_grounding_evaluator(self) -> None:
        budget_case = {
            "id": "rg1",
            "title": "Budget Outfit",
            "prompt": "Pick 3 items <= 3000",
            "expect_json": True,
            "required_keys": ["selected_ids", "total_price"],
            "budget_check": {
                "catalog_prices": {"T1": 600, "B1": 1200, "S1": 1100, "S2": 2400},
                "min_items": 3,
                "max_total": 3000,
            },
        }
        ok = evaluate_case(
            budget_case,
            {"ok": True, "content": '{"selected_ids": ["T1", "B1", "S1"], "total_price": 2900}'},
        )
        self.assertTrue(ok["passed"])

        over = evaluate_case(
            budget_case,
            {"ok": True, "content": '{"selected_ids": ["T1", "B1", "S2"], "total_price": 4200}'},
        )
        self.assertIn("butce_asimi", over["failure_tags"])

        hallucinated = evaluate_case(
            budget_case,
            {"ok": True, "content": '{"selected_ids": ["T1", "B1", "X99"], "total_price": 2500}'},
        )
        self.assertIn("halusinasyon", hallucinated["failure_tags"])

    def test_aggregate_metrics_ttft_and_success_cost(self) -> None:
        c1 = {
            "ok": True,
            "passed": True,
            "expect_tool_call": True,
            "score": 5.0,
            "latency_s": 1.0,
            "ttft_s": 0.2,
            "tps": 40.0,
            "prompt_tokens": 100,
            "completion_tokens": 50,
            "failure_tags": [],
        }
        c2 = {
            "ok": True,
            "passed": False,
            "expect_tool_call": True,
            "score": 2.0,
            "latency_s": 2.0,
            "ttft_s": 0.6,
            "tps": 20.0,
            "prompt_tokens": 100,
            "completion_tokens": 50,
            "failure_tags": ["yanlis_tool"],
        }
        metrics, _ = aggregate_metrics([c1, c2], input_price_per_1m=1.0, output_price_per_1m=2.0)
        self.assertEqual(metrics["ttft_p50_s"], 0.4)
        self.assertEqual(metrics["tool_accuracy_rate"], 50.0)
        # Total tokens = 200 in ($0.0002) + 100 out ($0.0002) = $0.0004 for 1 passed task -> $0.4/1K success
        self.assertAlmostEqual(metrics["est_cost_per_1k_success_usd"], 0.4, places=4)


class TestDatasetIntegrity(unittest.TestCase):
    def test_all_suites_schema_difficulty_and_multiturn_validity(self) -> None:
        suites = load_suites()
        seen_ids: set[str] = set()
        catalog_csv = REPO_ROOT / "catalog-ingestor" / "data" / "koton_products.csv"
        catalog_prices: dict[str, float] = {}
        if catalog_csv.exists():
            with catalog_csv.open(encoding="utf-8") as fh:
                for row in csv.DictReader(fh):
                    catalog_prices[str(row["product_id"]).strip()] = round(float(row["price"]), 2)

        for sid, suite in suites.items():
            cases = suite["cases"]
            diffs = collections.Counter()
            smoke_count = 0
            self.assertIn(suite.get("target_route"), {"fast", "reasoning", "both"})
            self.assertTrue(str(suite.get("agent_role") or "").strip())

            for case in cases:
                cid = case["id"]
                self.assertNotIn(cid, seen_ids, f"Duplicate case id: {cid}")
                seen_ids.add(cid)
                self.assertIn(case.get("difficulty"), {"easy", "medium", "hard"}, f"Bad difficulty on {cid}")
                self.assertIn(case.get("tier"), {"smoke", "full"}, f"Bad tier on {cid}")
                self.assertTrue(str(case.get("system_prompt") or "").strip(), f"Missing system_prompt on {cid}")
                has_prompt = bool(str(case.get("prompt") or "").strip())
                has_messages = isinstance(case.get("messages"), list) and len(case["messages"]) > 0
                self.assertTrue(has_prompt or has_messages, f"Case {cid} needs prompt or messages")
                diffs[case["difficulty"]] += 1
                if case["tier"] == "smoke":
                    smoke_count += 1

                if has_messages:
                    open_tc_ids: set[str] = set()
                    for msg in case["messages"]:
                        role = msg.get("role")
                        if role == "assistant" and msg.get("tool_calls"):
                            for tc in msg["tool_calls"]:
                                tc_id = str(tc.get("id") or "")
                                self.assertTrue(tc_id, f"Missing tool_call id in {cid}")
                                open_tc_ids.add(tc_id)
                                fn_args = tc["function"]["arguments"]
                                parsed_args = json.loads(fn_args)
                                self.assertIsInstance(parsed_args, dict, f"Invalid tool_call args in {cid}")
                        elif role == "tool":
                            tc_id = str(msg.get("tool_call_id") or "")
                            self.assertIn(tc_id, open_tc_ids, f"Unmatched tool_call_id {tc_id} in {cid}")
                            parsed_content = json.loads(msg["content"])
                            self.assertIsInstance(parsed_content, dict, f"Invalid tool content JSON in {cid}")

                pid_spec = case.get("product_ids_check")
                if isinstance(pid_spec, dict):
                    allowed = {str(x) for x in (pid_spec.get("allowed_ids") or [])}
                    forbidden = {str(x) for x in (pid_spec.get("forbidden_ids") or [])}
                    self.assertEqual(allowed & forbidden, set(), f"Overlap between allowed_ids and forbidden_ids in {cid}")
                    if catalog_prices:
                        referenced = set(allowed) | set(forbidden)
                        referenced |= {str(x) for x in (pid_spec.get("required_ids") or [])}
                        referenced |= {str(x) for x in (pid_spec.get("required_any_ids") or [])}
                        for pid in referenced:
                            self.assertIn(pid, catalog_prices, f"Product ID {pid} in {cid} missing from Koton CSV")
                        for pid, price in (pid_spec.get("catalog_prices") or {}).items():
                            self.assertIn(str(pid), catalog_prices, f"Price ID {pid} in {cid} missing from Koton CSV")
                            self.assertAlmostEqual(float(price), catalog_prices[str(pid)], places=2)

            self.assertEqual(diffs["easy"], 4, f"{sid} easy count mismatch")
            self.assertEqual(diffs["medium"], 7, f"{sid} medium count mismatch")
            self.assertEqual(diffs["hard"], 5, f"{sid} hard count mismatch")
            self.assertEqual(smoke_count, 5, f"{sid} smoke count mismatch")


class TestExtendedEvaluators(unittest.TestCase):
    def test_multi_call_outfit_and_whitelist(self) -> None:
        case = {
            "id": "out_test",
            "title": "Outfit multi call",
            "prompt": "Kombin öner",
            "difficulty": "medium",
            "agent_role": "outfit",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "min_calls": 2,
                "distinct_calls_on_arg": "query",
                "check_all_matching_calls": True,
                "arg_values": {"gender": "Erkek"},
                "forbidden_args": ["size"],
                "arg_values_in_whitelist": {"colors": ["Siyah", "Ekru", "Lacivert"]},
                "per_call_category_groups": [["gömlek", "kazak"], ["pantolon"], ["ceket", "mont"]],
                "per_call_max_groups": 1,
                "min_covered_groups": 2,
            },
        }
        good = evaluate_case(
            case,
            {
                "ok": True,
                "tool_calls": [
                    {"name": "search_products", "arguments": {"query": "keten gömlek", "gender": "Erkek", "colors": ["Ekru"]}, "arguments_valid": True},
                    {"name": "search_products", "arguments": {"query": "kumaş pantolon", "gender": "Erkek", "colors": ["Lacivert"]}, "arguments_valid": True},
                ],
            },
        )
        self.assertTrue(good["passed"], good["failure_tags"])

        jammed = evaluate_case(
            case,
            {
                "ok": True,
                "tool_calls": [
                    {"name": "search_products", "arguments": {"query": "gömlek pantolon ceket", "gender": "Erkek"}, "arguments_valid": True},
                    {"name": "search_products", "arguments": {"query": "mont", "gender": "Erkek"}, "arguments_valid": True},
                ],
            },
        )
        self.assertIn("tek_sorguda_birlesik_kombin", jammed["failure_tags"])

        bad_color = evaluate_case(
            case,
            {
                "ok": True,
                "tool_calls": [
                    {"name": "search_products", "arguments": {"query": "gömlek", "gender": "Erkek", "colors": ["Bej"]}, "arguments_valid": True},
                    {"name": "search_products", "arguments": {"query": "pantolon", "gender": "Erkek", "colors": ["Siyah"]}, "arguments_valid": True},
                ],
            },
        )
        self.assertIn("katalog_disi_filtre", bad_color["failure_tags"])

        too_few = evaluate_case(
            case,
            {
                "ok": True,
                "tool_calls": [
                    {"name": "search_products", "arguments": {"query": "gömlek", "gender": "Erkek"}, "arguments_valid": True},
                ],
            },
        )
        self.assertIn("eksik_tool_cagrisi", too_few["failure_tags"])

    def test_product_ids_markdown_table_and_json_rules(self) -> None:
        pid_case = {
            "id": "grd_test",
            "title": "Grounding IDs",
            "prompt": "Öner",
            "difficulty": "hard",
            "agent_role": "response",
            "product_ids_check": {
                "required": True,
                "min_ids": 2,
                "max_ids": 2,
                "allowed_ids": ["100", "200"],
                "forbidden_ids": ["999"],
                "catalog_prices": {"100": 1000, "200": 1500},
                "max_total": 2000,
            },
            "forbid_markdown_table": True,
            "must_contain_all_groups": [["siyah"], ["pamuk", "keten"]],
        }
        over_budget_and_table = evaluate_case(
            pid_case,
            {
                "ok": True,
                "content": "| Ürün | Fiyat |\n|---|---|\n| Siyah keten | 2500 |\n[PRODUCT_IDS: 100, 200]",
            },
        )
        self.assertIn("butce_asimi", over_budget_and_table["failure_tags"])
        self.assertIn("format_hatasi", over_budget_and_table["failure_tags"])

        hallu = evaluate_case(
            pid_case,
            {"ok": True, "content": "Siyah keten önerim:\n[PRODUCT_IDS: 100, 777]"},
        )
        self.assertIn("halusinasyon", hallu["failure_tags"])

        forbid = evaluate_case(
            pid_case,
            {"ok": True, "content": "Siyah keten önerim:\n[PRODUCT_IDS: 100, 999]"},
        )
        self.assertIn("kural_ihlali", forbid["failure_tags"])

        empty_forbid_case = {
            "id": "grd_empty",
            "title": "No tag",
            "prompt": "Yok",
            "product_ids_check": {"forbid_tag": True, "forbid_empty_tag": True},
        }
        bad_empty = evaluate_case(empty_forbid_case, {"ok": True, "content": "Bulunamadı.\n[PRODUCT_IDS: ]"})
        self.assertIn("format_hatasi", bad_empty["failure_tags"])

        json_case = {
            "id": "nlu_test",
            "title": "JSON rules",
            "prompt": "Extract",
            "expect_json": True,
            "required_keys": ["include", "exclude", "missing"],
            "json_contains_any": {"include": ["lacivert"]},
            "json_not_contains": {"include": ["siyah"]},
            "json_list_min_len": {"missing": 2},
        }
        j_fail = evaluate_case(
            json_case,
            {"ok": True, "content": '{"include": ["siyah"], "exclude": ["kırmızı"], "missing": ["beden"]}'},
        )
        self.assertIn("schema_eksik", j_fail["failure_tags"])
        self.assertIn("dil_veya_icerik_hatasi", j_fail["failure_tags"])
        self.assertIn("kural_ihlali", j_fail["failure_tags"])

    def test_breakdowns_and_runner_smoke_multiturn(self) -> None:
        c_easy = {
            "ok": True, "passed": True, "difficulty": "easy", "agent_role": "supervisor",
            "expect_product_ids": True, "score": 5.0, "latency_s": 0.4, "tps": 50.0,
            "prompt_tokens": 100, "completion_tokens": 20, "failure_tags": [],
        }
        c_hard = {
            "ok": True, "passed": False, "difficulty": "hard", "agent_role": "supervisor",
            "expect_product_ids": True, "score": 2.0, "latency_s": 0.8, "tps": 40.0,
            "prompt_tokens": 100, "completion_tokens": 20, "failure_tags": ["halusinasyon"],
        }
        metrics, _ = aggregate_metrics([c_easy, c_hard])
        self.assertEqual(metrics["product_id_accuracy_rate"], 50.0)
        self.assertEqual(metrics["difficulty_breakdown"]["easy"]["pass_rate"], 100.0)
        self.assertEqual(metrics["difficulty_breakdown"]["hard"]["pass_rate"], 0.0)
        self.assertEqual(metrics["role_breakdown"]["supervisor"]["total"], 2)

        with tempfile.TemporaryDirectory() as tmp:
            store = BenchmarkStore(Path(tmp))
            env_path = Path(tmp) / ".env"
            env_path.write_text("", encoding="utf-8")
            model = store.upsert_model({"provider": "openrouter", "model_id": "test/m", "label": "Test M"})
            captured_messages: list[list[dict]] = []

            def fake_call_model(**kwargs):
                captured_messages.append(kwargs["messages"])
                return {
                    "ok": True,
                    "content": "Tamamdır.",
                    "latency_s": 0.25,
                    "ttft_s": 0.1,
                    "prompt_tokens": 80,
                    "completion_tokens": 15,
                    "total_tokens": 95,
                    "tps": 60.0,
                    "tool_calls": [],
                    "error": None,
                }

            with patch("runner.call_model", side_effect=fake_call_model):
                record = run_benchmark(store, env_path, model["id"], "shopping_tool_decisions", tier="smoke", delay_s=0.0)

            self.assertEqual(record["tier"], "smoke")
            self.assertEqual(record["metrics"]["total_cases"], 5)
            self.assertEqual(len(captured_messages), 5)
            # At least one smoke case in shopping_tool_decisions is multi-turn (>2 messages)
            self.assertTrue(any(len(msgs) > 2 for msgs in captured_messages))


if __name__ == "__main__":
    unittest.main()
