"""Thread-safe JSON persistence for registered models and cumulative benchmark results."""

from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


def make_model_entry_id(provider: str, model_id: str) -> str:
    """Create a deterministic, URL-safe key for a provider+model pair."""
    return f"{provider.strip().lower()}::{model_id.strip()}"


class BenchmarkStore:
    """Atomic JSON storage managing models.json and results.json."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir)
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.models_path = self.base_dir / "models.json"
        self.results_path = self.base_dir / "results.json"
        self._lock = threading.Lock()
        self._ensure_file(self.models_path, [])
        self._ensure_file(self.results_path, [])

    def _ensure_file(self, path: Path, default: Any) -> None:
        if not path.exists():
            self._write_json_atomic(path, default)

    def _read_json(self, path: Path) -> list[dict[str, Any]]:
        if not path.exists():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return []
        return data if isinstance(data, list) else []

    def _write_json_atomic(self, path: Path, payload: Any) -> None:
        tmp_path = path.with_suffix(path.suffix + ".tmp")
        tmp_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(tmp_path, path)

    def list_models(self) -> list[dict[str, Any]]:
        with self._lock:
            return self._read_json(self.models_path)

    def get_model(self, entry_id: str) -> dict[str, Any] | None:
        with self._lock:
            for item in self._read_json(self.models_path):
                if item.get("id") == entry_id:
                    return item
        return None

    def upsert_model(self, entry: dict[str, Any]) -> dict[str, Any]:
        """Insert or update a model record by id (or provider+model_id)."""
        provider = str(entry["provider"]).strip().lower()
        model_id = str(entry["model_id"]).strip()
        entry_id = str(entry.get("id") or make_model_entry_id(provider, model_id))
        now = utc_now_iso()

        with self._lock:
            models = self._read_json(self.models_path)
            existing_idx = next(
                (i for i, item in enumerate(models) if item.get("id") == entry_id),
                None,
            )
            if existing_idx is not None:
                current = dict(models[existing_idx])
                current.update(entry)
                current["id"] = entry_id
                current["provider"] = provider
                current["model_id"] = model_id
                current["label"] = str(current.get("label") or model_id).strip()
                current["input_price_per_1m"] = float(current.get("input_price_per_1m") or 0.0)
                current["output_price_per_1m"] = float(current.get("output_price_per_1m") or 0.0)
                current["updated_at"] = now
                models[existing_idx] = current
                saved = current
            else:
                saved = {
                    "id": entry_id,
                    "provider": provider,
                    "model_id": model_id,
                    "label": str(entry.get("label") or model_id).strip(),
                    "input_price_per_1m": float(entry.get("input_price_per_1m") or 0.0),
                    "output_price_per_1m": float(entry.get("output_price_per_1m") or 0.0),
                    "last_ping_ok": entry.get("last_ping_ok"),
                    "last_ping_latency_s": entry.get("last_ping_latency_s"),
                    "last_ping_reply": entry.get("last_ping_reply"),
                    "last_ping_error": entry.get("last_ping_error"),
                    "last_request_url": entry.get("last_request_url"),
                    "online_specs": entry.get("online_specs"),
                    "created_at": now,
                    "updated_at": now,
                }
                models.append(saved)

            self._write_json_atomic(self.models_path, models)
            return saved

    def delete_model(self, entry_id: str) -> bool:
        with self._lock:
            models = self._read_json(self.models_path)
            filtered = [item for item in models if item.get("id") != entry_id]
            if len(filtered) == len(models):
                return False
            self._write_json_atomic(self.models_path, filtered)
            return True

    def list_results(self, suite_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            results = self._read_json(self.results_path)
        if suite_id:
            results = [item for item in results if item.get("suite_id") == suite_id]
        # Newest first
        return sorted(results, key=lambda r: r.get("timestamp", ""), reverse=True)

    def get_result(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            for item in self._read_json(self.results_path):
                if item.get("run_id") == run_id:
                    return item
        return None

    def append_result(self, run_record: dict[str, Any]) -> dict[str, Any]:
        record = dict(run_record)
        record.setdefault("run_id", str(uuid.uuid4())[:8])
        record.setdefault("timestamp", utc_now_iso())
        with self._lock:
            results = self._read_json(self.results_path)
            results.append(record)
            self._write_json_atomic(self.results_path, results)
        return record

    def delete_result(self, run_id: str) -> bool:
        with self._lock:
            results = self._read_json(self.results_path)
            filtered = [item for item in results if item.get("run_id") != run_id]
            if len(filtered) == len(results):
                return False
            self._write_json_atomic(self.results_path, filtered)
            return True
