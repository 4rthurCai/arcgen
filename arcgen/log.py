"""Readable progress lines on stdout (the platform's run log) plus a JSON-lines trace under the output directory."""

import json
import os
import re
import threading
import time
from pathlib import Path

_lock = threading.Lock()
_trace: Path | None = None
_started = time.monotonic()
SECRET_VARIABLES = ("OPENAI_API_KEY",)


def configure(output: Path) -> None:
    global _trace
    _trace = output / ".arcgen" / "trace.jsonl"
    _trace.parent.mkdir(parents=True, exist_ok=True)


def scrub(text) -> str:
    """Credentials never reach the run log, whatever a command or the model printed."""
    text = re.sub(r"\bsk-[A-Za-z0-9_-]{8,}", "sk-REDACTED", str(text))
    for name in SECRET_VARIABLES:
        value = os.environ.get(name)
        if value and len(value) >= 8:
            text = text.replace(value, "REDACTED")
    return text


def one_line(text, limit: int = 160) -> str:
    return " ".join(str(text).split())[:limit]


def tokens(count) -> str:
    count = count or 0
    return f"{count / 1000:.1f}K" if count >= 1000 else str(count)


def info(message: str) -> None:
    with _lock:
        print(f"[{time.monotonic() - _started:7.1f}s] {scrub(message)}", flush=True)


def record(event: str, **data) -> None:
    if _trace is None:
        return
    with _lock, _trace.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"t": round(time.monotonic() - _started, 3), "event": event, **data}, ensure_ascii=False) + "\n")
