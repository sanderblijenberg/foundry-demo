"""Append-only audit log: one JSON line per tool call, success or failure."""
from __future__ import annotations

import functools
import inspect
import json
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

_lock = threading.Lock()
MAX_ARG_CHARS = 500


def log_path() -> Path:
    return Path(os.environ.get("AUDIT_LOG_PATH", "logs/audit.jsonl"))


def write(record: dict) -> None:
    path = log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, default=str)
    with _lock, path.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")
    if os.environ.get("AUDIT_STDOUT"):
        print("AUDIT " + line, flush=True)


def _clip(value):
    if value is None or isinstance(value, (bool, int, float)):
        return value
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    return text if len(text) <= MAX_ARG_CHARS else text[:MAX_ARG_CHARS] + "...(clipped)"


def audited(fn):
    """Log every call of an async tool function: arguments, outcome, duration."""
    sig = inspect.signature(fn)

    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        bound = sig.bind_partial(*args, **kwargs)
        call_id = uuid.uuid4().hex[:12]
        start = time.perf_counter()
        record = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "call_id": call_id,
            "tool": fn.__name__,
            "arguments": {k: _clip(v) for k, v in bound.arguments.items()},
        }
        try:
            result = await fn(*args, **kwargs)
            record["outcome"] = "ok"
            return result
        except Exception as exc:  # logged, then re-raised so the client sees the error
            record["outcome"] = "error"
            record["error"] = _clip(str(exc))
            raise
        finally:
            record["duration_ms"] = round((time.perf_counter() - start) * 1000, 1)
            write(record)

    return wrapper


def read_all() -> list[dict]:
    path = log_path()
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
