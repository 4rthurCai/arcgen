"""Plain progress output plus a JSON-lines trace under the output directory."""

import json
import threading
import time
from pathlib import Path

_lock = threading.Lock()
_trace: Path | None = None
_started = time.monotonic()


def configure(output: Path) -> None:
    global _trace
    _trace = output / ".arcgen" / "trace.jsonl"
    _trace.parent.mkdir(parents=True, exist_ok=True)


def info(message: str) -> None:
    with _lock:
        print(f"[{time.monotonic() - _started:7.1f}s] {message}", flush=True)


def record(event: str, **data) -> None:
    if _trace is None:
        return
    with _lock, _trace.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"t": round(time.monotonic() - _started, 3), "event": event, **data}, ensure_ascii=False) + "\n")
