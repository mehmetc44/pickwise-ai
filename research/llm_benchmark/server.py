"""Local HTTP server for LLM Benchmark Studio (zero external web dependencies)."""

from __future__ import annotations

import json
import os
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from catalog import fetch_model_online_specs
from providers import (
    PROVIDERS,
    delete_provider,
    get_provider_statuses,
    ping_model,
    save_env_key,
    sync_providers,
    upsert_provider,
)
from runner import run_benchmark
from store import BenchmarkStore, make_model_entry_id
from suites import get_suite, list_suites_summary

ENV_PATH = BASE_DIR / ".env"
STATIC_INDEX = BASE_DIR / "static" / "index.html"
STORE = BenchmarkStore(BASE_DIR)


def _read_json_body(handler: BaseHTTPRequestHandler) -> dict[str, Any]:
    length = int(handler.headers.get("Content-Length") or 0)
    if length <= 0:
        return {}
    raw = handler.rfile.read(length)
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("JSON gövdesi bir nesne olmalıdır.")
    return data


def _send_json(handler: BaseHTTPRequestHandler, payload: Any, status: int = 200) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


class BenchmarkHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/" or path == "/index.html":
            if not STATIC_INDEX.exists():
                self.send_error(HTTPStatus.NOT_FOUND, "index.html bulunamadı")
                return
            html_bytes = STATIC_INDEX.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html_bytes)))
            self.end_headers()
            self.wfile.write(html_bytes)
            return

        if path == "/api/providers":
            _send_json(self, {"providers": get_provider_statuses(ENV_PATH)})
            return

        if path == "/api/models":
            _send_json(self, {"models": STORE.list_models()})
            return

        if path == "/api/suites":
            _send_json(self, {"suites": list_suites_summary()})
            return

        if path.startswith("/api/suites/"):
            suite_id = unquote(path[len("/api/suites/"):]).strip("/")
            suite = get_suite(suite_id)
            if suite is None:
                _send_json(self, {"error": f"Test seti bulunamadı: {suite_id}"}, status=404)
                return
            _send_json(self, {"suite": suite})
            return

        if path == "/api/results":
            qs = parse_qs(parsed.query)
            suite_id = (qs.get("suite_id") or [None])[0] or None
            _send_json(self, {"results": STORE.list_results(suite_id=suite_id)})
            return

        _send_json(self, {"error": "Endpoint bulunamadı"}, status=404)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path

        try:
            body = _read_json_body(self)
        except Exception as exc:
            _send_json(self, {"error": f"Geçersiz JSON: {exc}"}, status=400)
            return

        if path == "/api/providers":
            try:
                provider = upsert_provider(body)
                api_key = str(body.get("api_key") or "").strip()
                if api_key:
                    save_env_key(ENV_PATH, provider["env_key"], api_key)
                _send_json(self, {"provider": provider, "providers": get_provider_statuses(ENV_PATH)}, status=201)
            except ValueError as exc:
                _send_json(self, {"error": str(exc)}, status=400)
            return

        if path == "/api/models/test-and-save":
            sync_providers()
            provider = str(body.get("provider") or "").strip().lower()
            model_id = str(body.get("model_id") or "").strip()
            label = str(body.get("label") or model_id).strip()
            save_even_if_failed = bool(body.get("save_even_if_failed"))

            if provider not in PROVIDERS:
                _send_json(self, {"error": f"Geçersiz provider: {provider}"}, status=400)
                return
            if not model_id:
                _send_json(self, {"error": "Model adı boş olamaz."}, status=400)
                return

            try:
                in_price = float(body.get("input_price_per_1m") or 0.0)
                out_price = float(body.get("output_price_per_1m") or 0.0)
            except (TypeError, ValueError):
                _send_json(self, {"error": "Fiyat alanları sayısal olmalıdır."}, status=400)
                return

            ping = ping_model(provider, model_id, ENV_PATH)
            saved_model = None
            if ping["ok"] or save_even_if_failed:
                online_specs = None
                try:
                    specs_res = fetch_model_online_specs(provider, model_id, ENV_PATH, timeout=8.0)
                    if specs_res.get("ok"):
                        online_specs = specs_res.get("specs")
                except Exception:
                    online_specs = None
                saved_model = STORE.upsert_model(
                    {
                        "id": make_model_entry_id(provider, model_id),
                        "provider": provider,
                        "model_id": model_id,
                        "label": label,
                        "input_price_per_1m": in_price,
                        "output_price_per_1m": out_price,
                        "last_ping_ok": bool(ping["ok"]),
                        "last_ping_latency_s": ping["latency_s"],
                        "last_ping_reply": (ping.get("content") or "")[:120],
                        "last_ping_error": ping.get("error"),
                        "last_request_url": ping.get("request_url"),
                        "online_specs": online_specs,
                    }
                )

            _send_json(
                self,
                {
                    "ping": ping,
                    "saved": saved_model is not None,
                    "model": saved_model,
                },
                status=200,
            )
            return

        if path.startswith("/api/models/") and path.endswith("/ping"):
            raw_id = path[len("/api/models/") : -len("/ping")]
            entry_id = unquote(raw_id)
            model = STORE.get_model(entry_id)
            if model is None:
                _send_json(self, {"error": "Model bulunamadı."}, status=404)
                return

            ping = ping_model(model["provider"], model["model_id"], ENV_PATH)
            updated = STORE.upsert_model(
                {
                    **model,
                    "last_ping_ok": bool(ping["ok"]),
                    "last_ping_latency_s": ping["latency_s"],
                    "last_ping_reply": (ping.get("content") or "")[:120],
                    "last_ping_error": ping.get("error"),
                    "last_request_url": ping.get("request_url"),
                }
            )
            _send_json(self, {"ping": ping, "model": updated})
            return

        if path.startswith("/api/models/") and path.endswith("/specs"):
            raw_id = path[len("/api/models/") : -len("/specs")]
            entry_id = unquote(raw_id)
            model = STORE.get_model(entry_id)
            if model is None:
                _send_json(self, {"error": "Model bulunamadı."}, status=404)
                return

            specs_res = fetch_model_online_specs(model["provider"], model["model_id"], ENV_PATH)
            updated = model
            if specs_res.get("ok") and specs_res.get("specs"):
                updated = STORE.upsert_model(
                    {
                        **model,
                        "online_specs": specs_res["specs"],
                    }
                )
            _send_json(
                self,
                {
                    "ok": bool(specs_res.get("ok")),
                    "specs": specs_res.get("specs"),
                    "error": specs_res.get("error"),
                    "model": updated,
                },
            )
            return

        if path == "/api/run":
            model_ids = body.get("model_ids") or []
            if not isinstance(model_ids, list) or not model_ids:
                _send_json(self, {"error": "En az bir model seçmelisiniz."}, status=400)
                return

            suite_id = str(body.get("suite_id") or "shopping_tool_decisions").strip()
            tier_raw = str(body.get("tier") or "full").strip().lower()
            tier = "smoke" if tier_raw == "smoke" else "full"
            judge_model_id = str(body.get("judge_model_id") or "").strip() or None
            custom_case = body.get("custom_case") if suite_id == "custom" else None
            try:
                delay_s = max(0.0, float(body.get("delay_s") if body.get("delay_s") is not None else 1.0))
            except (TypeError, ValueError):
                delay_s = 1.0

            runs: list[dict[str, Any]] = []
            errors: list[dict[str, str]] = []
            for entry_id in model_ids:
                try:
                    record = run_benchmark(
                        store=STORE,
                        env_path=ENV_PATH,
                        model_entry_id=str(entry_id),
                        suite_id=suite_id,
                        tier=tier,
                        delay_s=delay_s,
                        judge_model_entry_id=judge_model_id,
                        custom_case=custom_case,
                    )
                    runs.append(record)
                except Exception as exc:
                    errors.append({"model_id": str(entry_id), "error": str(exc)})

            _send_json(self, {"runs": runs, "errors": errors})
            return

        _send_json(self, {"error": "Endpoint bulunamadı"}, status=404)

    def do_DELETE(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path

        if path.startswith("/api/providers/"):
            key = unquote(path[len("/api/providers/") :]).strip("/")
            deleted = delete_provider(key)
            _send_json(self, {"deleted": deleted}, status=200 if deleted else 404)
            return

        if path.startswith("/api/models/"):
            entry_id = unquote(path[len("/api/models/") :])
            deleted = STORE.delete_model(entry_id)
            _send_json(self, {"deleted": deleted}, status=200 if deleted else 404)
            return

        if path.startswith("/api/results/"):
            run_id = unquote(path[len("/api/results/") :])
            deleted = STORE.delete_result(run_id)
            _send_json(self, {"deleted": deleted}, status=200 if deleted else 404)
            return

        _send_json(self, {"error": "Endpoint bulunamadı"}, status=404)


def main() -> None:
    port = int(os.getenv("BENCHMARK_PORT", "8787"))
    host = os.getenv("BENCHMARK_HOST", "127.0.0.1")
    server = ThreadingHTTPServer((host, port), BenchmarkHandler)
    print(f"LLM Benchmark Studio çalışıyor: http://{host}:{port}", flush=True)
    print(f"API Key dosyası: {ENV_PATH}", flush=True)
    print(f"Kayıt dosyaları: {STORE.models_path} | {STORE.results_path}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nSunucu kapatıldı.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
