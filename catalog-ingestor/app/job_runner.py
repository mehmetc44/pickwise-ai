"""Thread-safe background job controller for long-running Streamlit ingestor actions."""

from __future__ import annotations

import threading
import time
from typing import Any, Callable


class JobRunner:
    """Manage a single active background job with live progress and cooperative stop."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._state: dict[str, Any] = {
            "name": "",
            "status": "idle",
            "message": "",
            "current": 0,
            "total": 0,
            "started_at": None,
            "finished_at": None,
            "result": None,
            "error": None,
            "logs": [],
        }

    def is_running(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def _update(self, **kwargs: Any) -> None:
        with self._lock:
            self._state.update(kwargs)

    def _append_log(self, line: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        with self._lock:
            logs = self._state["logs"]
            logs.append(f"[{stamp}] {line}")
            if len(logs) > 80:
                del logs[:-80]

    def start(
        self,
        name: str,
        target: Callable[[threading.Event, Callable[[int, int, str], None]], Any],
    ) -> bool:
        """Launch a background job if none is currently running."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            self._stop_event = threading.Event()
            stop_event = self._stop_event
            self._state = {
                "name": name,
                "status": "running",
                "message": "starting...",
                "current": 0,
                "total": 0,
                "started_at": time.time(),
                "finished_at": None,
                "result": None,
                "error": None,
                "logs": [f"[{time.strftime('%H:%M:%S')}] Started job: {name}"],
            }

        def report(current: int, total: int, message: str) -> None:
            self._update(current=current, total=total, message=message)
            self._append_log(message)

        def runner() -> None:
            try:
                result = target(stop_event, report)
                stopped = stop_event.is_set()
                self._update(
                    status="stopped" if stopped else "done",
                    result=result,
                    finished_at=time.time(),
                )
                self._append_log("Stopped by user." if stopped else "Completed successfully.")
            except Exception as exc:
                self._update(
                    status="error",
                    error=str(exc),
                    finished_at=time.time(),
                )
                self._append_log(f"ERROR: {exc}")

        thread = threading.Thread(target=runner, name=f"ingestor-{name}", daemon=True)
        with self._lock:
            self._thread = thread
        thread.start()
        return True

    def stop(self) -> None:
        """Signal the currently running job to stop cooperatively."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                self._stop_event.set()
                self._state["message"] = "stopping and saving..."

    def snapshot(self) -> dict[str, Any]:
        """Return a thread-safe copy of the current job state."""
        with self._lock:
            snap = dict(self._state)
            snap["logs"] = list(self._state["logs"])
            snap["running"] = self._thread is not None and self._thread.is_alive()
            return snap

