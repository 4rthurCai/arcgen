"""Chat client for JSON and multi-file text responses, with repair, usage totals and tracing."""

import json
import os
import re
import threading
import time

from openai import APIConnectionError, APITimeoutError, OpenAI, OpenAIError

from arcgen import log
from arcgen.config import MAX_OUTPUT_TOKENS, MODEL, REQUEST_TIMEOUT

JSON_RULE = "Return exactly one JSON object and nothing else (no Markdown fences)."


class ModelError(RuntimeError):
    """The model could not produce an acceptable response within the attempt budget."""


class CapacityError(ModelError):
    """A slow proxy 502 or a timeout: the request is too large, so callers shrink it instead of resending."""


# A 502/503/429 or dropped connection that fails fast is transient (the teammate's harness sees the same and
# retries the identical request); one that fails after a long wait is a size/timeout limit, so we shrink.
TRANSIENT_STATUS = {429, 500, 502, 503, 504}
QUICK_FAILURE_SECONDS = 90
RETRY_DELAYS = (3, 10)
# A call that cannot be made smaller (the spec, a screenshot, one repair turn) also retries a slow 502 or a
# timeout: on 2026-11-06 a Keep run lost everything when the spec's first attempt got a 502 after 180 s.
SLOW_RETRY_DELAY = 15


def _capacity(error) -> bool:
    return getattr(error, 'status_code', None) in {408, 502, 504} or isinstance(error, APITimeoutError)


def _transient(error, seconds: float) -> bool:
    if isinstance(error, APITimeoutError):
        return False
    status = getattr(error, 'status_code', None)
    if status == 429:
        return True
    return (status in TRANSIENT_STATUS or isinstance(error, APIConnectionError)) and seconds < QUICK_FAILURE_SECONDS


class ToolsUnsupported(ModelError):
    """The provider rejects function calling."""


class ReasoningRejected(ModelError):
    """The provider rejects reasoning_content in assistant history."""


class Usage:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.totals = {"calls": 0, "failed": 0, "prompt_tokens": 0, "completion_tokens": 0,
            "cached_prompt_tokens": 0, "reasoning_tokens": 0, "seconds": 0.0}

    def add(self, usage, seconds: float, failed: bool = False) -> None:
        with self.lock:
            self.totals["calls"] += 1
            self.totals["failed"] += int(failed)
            self.totals["seconds"] += seconds
            if usage is not None:
                self.totals["prompt_tokens"] += getattr(usage, "prompt_tokens", 0) or 0
                self.totals["completion_tokens"] += getattr(usage, "completion_tokens", 0) or 0
                self.totals["cached_prompt_tokens"] += cached_tokens(usage)
                self.totals["reasoning_tokens"] += reasoning_tokens(usage)


def reasoning_tokens(usage) -> int:
    details = getattr(usage, "completion_tokens_details", None)
    return int((details.get("reasoning_tokens", 0) if isinstance(details, dict)
        else getattr(details, "reasoning_tokens", 0)) or 0)


def cached_tokens(usage) -> int:
    """Prompt tokens served from the provider's prefix cache (DeepSeek or OpenAI usage fields)."""
    hit = getattr(usage, "prompt_cache_hit_tokens", None)
    if hit is None:
        details = getattr(usage, "prompt_tokens_details", None)
        hit = getattr(details, "cached_tokens", None) if details is not None else None
    if hit is None and isinstance(getattr(usage, "model_extra", None), dict):
        hit = usage.model_extra.get("prompt_cache_hit_tokens")
    return int(hit or 0)


USAGE = Usage()


def _client() -> OpenAI:
    key, base = os.environ.get("OPENAI_API_KEY"), os.environ.get("OPENAI_BASE_URL")
    if not key or not base:
        raise RuntimeError("OPENAI_API_KEY and OPENAI_BASE_URL must be set")
    return OpenAI(api_key=key, base_url=base, timeout=REQUEST_TIMEOUT, max_retries=0)


_shared: OpenAI | None = None
_reasoning = {"supported": True}
_json_mode = {"supported": True}


def client() -> OpenAI:
    global _shared
    if _shared is None:
        _shared = _client()
    return _shared


def parse_json(text: str) -> dict:
    """Parse a JSON object, tolerating a Markdown fence around it."""
    text = text.strip()
    fenced = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.S)
    if fenced:
        text = fenced.group(1)
    value = json.loads(text)
    if not isinstance(value, dict):
        raise ValueError("The response must be a JSON object")
    return value


def _complete(messages: list[dict], label: str, json_mode: bool = True, max_tokens=None, tools=None, timeout=None,
        slow_retries: int = 0):
    options = {"model": MODEL, "messages": messages, "max_tokens": max_tokens or MAX_OUTPUT_TOKENS}
    if tools:
        options['tools'] = tools
    if timeout is not None:
        options['timeout'] = timeout
    if json_mode and _json_mode["supported"]:
        options["response_format"] = {"type": "json_object"}
    if _reasoning["supported"]:
        options.update(reasoning_effort="low", extra_body={"thinking": {"type": "enabled"}})
    response = failure = None
    fast, slow, attempt = list(RETRY_DELAYS), slow_retries, 0
    while True:
        attempt += 1
        started = time.monotonic()
        try:
            response = client().chat.completions.create(**options)
            break
        except OpenAIError as error:
            seconds = time.monotonic() - started
            if fast and _transient(error, seconds):
                delay = fast.pop(0)
            elif slow and _capacity(error):
                slow, delay = slow - 1, SLOW_RETRY_DELAY
            else:
                failure = error
                break
            USAGE.add(None, seconds, failed=True)
            log.record('model_retry', label=label, attempt=attempt, delay=delay, seconds=round(seconds, 1),
                error=str(error)[:500])
            log.info(f'{label}: provider error ({getattr(error, "status_code", type(error).__name__)}) after '
                f'{seconds:.0f}s; retrying in {delay}s')
            time.sleep(delay)
    if failure is not None:
        error = failure
        bad_request = getattr(error, 'status_code', None) in {400, 422}
        if tools and bad_request and ('reasoning_content' in str(error).lower() or
                any(word in str(error).lower() for word in ('tools', 'function calling', 'tool_choice'))):
            USAGE.add(None, time.monotonic() - started, failed=True)
            kind = ReasoningRejected if 'reasoning_content' in str(error).lower() else ToolsUnsupported
            log.record('model_error', label=label, error=str(error))
            raise kind(str(error)) from error
        rejected = getattr(error, "status_code", None) in {400, 422} and any(
            word in str(error).lower() for word in ("reasoning", "thinking"))
        if rejected and _reasoning["supported"]:
            _reasoning["supported"] = False
            return _complete(messages, label, json_mode, max_tokens, tools, timeout, slow_retries)
        if getattr(error, "status_code", None) in {400, 422} and "response_format" in options:
            _json_mode["supported"] = False
            return _complete(messages, label, json_mode, max_tokens, tools, timeout, slow_retries)
        USAGE.add(None, time.monotonic() - started, failed=True)
        log.record("model_error", label=label, error=str(error))
        if _capacity(error):
            raise CapacityError(f'{label}: proxy capacity/timeout: {error}') from error
        raise ModelError(f"{label}: request failed: {error}") from error
    seconds = time.monotonic() - started
    USAGE.add(response.usage, seconds)
    choice = response.choices[0] if response.choices else None
    log.record("model_call", label=label, seconds=round(seconds, 2),
        prompt_tokens=getattr(response.usage, "prompt_tokens", None),
        completion_tokens=getattr(response.usage, "completion_tokens", None),
        cached_prompt_tokens=cached_tokens(response.usage) if response.usage is not None else None,
        reasoning_tokens=reasoning_tokens(response.usage) if response.usage is not None else None,
        finish=getattr(choice, "finish_reason", None))
    return choice


def ask_json(system: str, user: str, label: str, validate=None, attempts: int = 3) -> dict:
    """Ask for a JSON object; parse or validation errors are sent back for repair."""
    messages = [{"role": "system", "content": system.rstrip() + "\n" + JSON_RULE},
        {"role": "user", "content": user}]
    error = None
    for attempt in range(1, attempts + 1):
        choice = _complete(messages, f"{label} #{attempt}", slow_retries=2)  # JSON calls cannot be shrunk
        content = (choice.message.content or "") if choice else ""
        try:
            if choice is not None and choice.finish_reason == "length":
                raise ValueError("The response was truncated; return a shorter complete JSON object")
            value = parse_json(content)
            return validate(value) if validate else value
        except (ValueError, KeyError, TypeError) as caught:
            error = caught
            log.record("rejected_response", label=label, attempt=attempt, error=str(caught), body=content[:4096])
            log.info(f"{label}: response rejected ({caught}); repairing")
            messages = [*messages[:2], {"role": "assistant", "content": content[:20000]},
                {"role": "user", "content": f"Your previous response was rejected: {caught}\n"
                    "Return the complete corrected JSON object."}]
    raise ModelError(f"{label}: no acceptable response after {attempts} attempts: {error}")


def ask_text(system: str, user, label: str, parse, attempts: int = 2, preserve_partial: bool = False, max_tokens=None):
    """Ask for free text (e.g. file blocks); `parse` raises ValueError to request a repair."""
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    error = None
    for attempt in range(1, attempts + 1):
        choice = _complete(messages, f"{label} #{attempt}", json_mode=False, max_tokens=max_tokens)
        content = (choice.message.content or "") if choice else ""
        try:
            if choice is not None and choice.finish_reason == "length" and not preserve_partial:
                raise ValueError("The response was truncated; split large files and keep code concise")
            return parse(content)
        except ValueError as caught:
            error = caught
            log.record("rejected_response", label=label, attempt=attempt, error=str(caught), body=content[:4096])
            log.info(f"{label}: response rejected ({caught}); repairing")
            if preserve_partial:
                messages = [*messages[:2], {"role": "user", "content":
                    f"Completed allowed files were saved. {caught}\n"
                    "Return only the requested missing/corrected files. Do not repeat saved files."}]
                continue
            messages = [*messages[:2], {"role": "assistant", "content": content[:40000]},
                {"role": "user", "content": f"Your previous response was rejected: {caught}\n"
                    "Return the complete corrected response in the required format."}]
    raise ModelError(f"{label}: no acceptable response after {attempts} attempts: {error}")


def usage_summary() -> dict:
    with USAGE.lock:
        return dict(USAGE.totals)
