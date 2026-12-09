"""Chat client for JSON and multi-file text responses, with repair, usage totals and tracing."""

from collections import deque
from contextlib import suppress
from datetime import datetime, timezone
import json
import os
import random
import re
import threading
import time

from openai import APIConnectionError, APITimeoutError, OpenAI, OpenAIError
from openai.types.chat import ChatCompletionMessage, ChatCompletionMessageToolCall
from openai.types.chat.chat_completion import ChatCompletion, Choice
from openai.types.chat.chat_completion_message_tool_call import Function

from arcgen import log, request_window, stream_diagnostics
from arcgen.reconnect import network
from arcgen.config import MAX_OUTPUT_TOKENS, MODEL, REASONING, REQUEST_TIMEOUT, REQUESTS_PER_MINUTE, STREAM

JSON_RULE = "Return exactly one JSON object and nothing else (no Markdown fences)."


class ModelError(RuntimeError):
    """The model could not produce an acceptable response within the attempt budget."""


class CapacityError(ModelError):
    """A slow proxy 502 or a timeout: the request is too large, so callers shrink it instead of resending."""

    def __init__(self, message='', partial=''):
        super().__init__(message)
        self.partial = partial  # content from a single response, never tool arguments or reasoning
        self.direct_draft = False


class ContextOverflow(ModelError):
    """The provider rejected input size; compact history before any retry."""


class DirectDraftLimit(CapacityError):
    """The direct writer used its output allowance. Its complete test prefix can still be validated."""


# Retry policy modeled on deepseek-harness (llm/src/retry-policy.ts): retry empty responses, rate limits,
# server errors and dropped connections up to 5 times with exponential backoff, symmetric jitter and a capped
# provider Retry-After. Platform 502s come in bursts of a minute or more, so our delays are 1-16 s, capped at 20 s.
# A failure after a long wait is a size/timeout limit: callers that can shrink do that instead (slow_retries=0).
TRANSIENT_STATUS = {429, 500, 502, 503, 504}
QUICK_FAILURE_SECONDS = 90
MAX_RETRIES = 5
MAX_RECONNECT_REPLAYS = 2  # An interrupted POST may already have incurred charges.
BACKOFF_INITIAL, BACKOFF_MAX, BACKOFF_JITTER = 1.0, 20.0, 0.1


def _retry_after(error) -> float | None:
    headers = getattr(getattr(error, 'response', None), 'headers', None)
    try:
        return float(headers.get('retry-after')) if headers is not None else None
    except (TypeError, ValueError, AttributeError):
        return None


RATE_LIMIT_WAIT = 65  # a per-minute quota (school gateway: 300K tokens) needs up to a full window
RESETS_AT = re.compile(r'resets at:?\s*(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2})\s*UTC', re.I)


def _backoff(retry: int, error=None) -> float:
    after = _retry_after(error)
    if getattr(error, 'status_code', None) == 429:
        reset = RESETS_AT.search(str(error))
        if reset:
            moment = datetime.fromisoformat(reset[1].replace(' ', 'T')).replace(tzinfo=timezone.utc)
            after = (moment - datetime.now(timezone.utc)).total_seconds() + 1
            if not 0 < after <= RATE_LIMIT_WAIT:
                # The school gateway labels Beijing time as UTC; any whole-hour offset leaves the true wait.
                after %= 3600
        if after is not None:
            return min(max(after, 1.0), RATE_LIMIT_WAIT)
    if after is not None and 0 <= after <= BACKOFF_MAX:
        return after
    delay = min(BACKOFF_INITIAL * 2 ** (retry - 1), BACKOFF_MAX)
    return min(delay * (1 - BACKOFF_JITTER + 2 * BACKOFF_JITTER * random.random()), BACKOFF_MAX)


def _empty(response) -> bool:
    """No choice, or no content and no tool call without a length stop: the provider dropped the answer."""
    choice = response.choices[0] if getattr(response, 'choices', None) else None
    if choice is None:
        return True
    message = getattr(choice, 'message', None)
    return (getattr(choice, 'finish_reason', None) != 'length' and not getattr(message, 'content', None)
        and not getattr(message, 'tool_calls', None))
# A call that cannot be made smaller (the spec, a screenshot, one repair turn) also retries a slow 502 or a
# timeout: on 2026-11-06 a Keep run lost everything when the spec's first attempt got a 502 after 180 s.
SLOW_RETRY_DELAY = 15
JSON_REPAIR_CHARS = 200_000  # about 60K tokens; a large spec is about 30K characters


def _proxy_connection_reset(error) -> bool:
    """Some gateways return HTTP 400 when their own connection to the model resets."""
    body = getattr(error, 'body', None)
    if getattr(error, 'status_code', None) != 400 or not isinstance(body, dict):
        return False
    detail = body.get('error', body)
    if not isinstance(detail, dict):
        return False
    message = detail.get('message')
    if isinstance(message, str) and detail.get('param') is None and re.fullmatch(
            r'stream error: stream ID \d+; PROTOCOL_ERROR; received from peer'
            r'(?: \(request id: [\w.-]+\))?', message, re.I):
        return True
    if isinstance(message, str) and not detail.get('param') and re.fullmatch(
            r'Post "https?://[^"\s]+": (?:read|write) tcp [^\s]+:\d+->[^\s]+:\d+: '
            r'(?:read|write): connection reset by peer(?: \(request id: [\w.-]+\))?', message, re.I):
        return True
    if detail.get('type') not in ('model_proxy_error', 'proxy_error', 'upstream_error'):
        return False
    upstream = detail.get('upstream')
    message = upstream.get('message') if isinstance(upstream, dict) else detail.get('message')
    return isinstance(message, str) and bool(re.search(r'\b(?:read|write) tcp\b[^\n]*?: connection reset by peer\b',
        message, re.I))


def _capacity(error) -> bool:
    return (getattr(error, 'status_code', None) in {408, 502, 504}
        or isinstance(error, (APITimeoutError, StreamInterrupted)) or _proxy_connection_reset(error))


def _transient(error, seconds: float) -> bool:
    if isinstance(error, APITimeoutError):
        return False
    status = getattr(error, 'status_code', None)
    if status == 429:
        return True
    return ((status in TRANSIENT_STATUS or isinstance(error, (APIConnectionError, StreamInterrupted)))
        and seconds < QUICK_FAILURE_SECONDS)


def _collect(stream, timing: dict | None = None) -> ChatCompletion:
    """Assemble streamed chunks into the non-streaming response shape the callers use. timing gets the time of the
    first delta (a long wait there is queueing at the endpoint, not slow generation) and the characters received."""
    content, reasoning, calls, finish, usage = [], [], {}, None, None
    timing = {} if timing is None else timing
    timing.setdefault('chars', 0)
    try:
        for chunk in stream:
            reported = getattr(chunk, 'usage', None)
            if reported is not None:
                usage = reported  # Cumulative snapshots, not increments.
            for choice in getattr(chunk, 'choices', None) or []:
                if finish is not None:
                    break  # Only usage may change after our single requested choice is complete.
                delta = choice.delta
                if delta is not None:
                    received = len(delta.content or '') + len(getattr(delta, 'reasoning_content', None) or '') + sum(
                        len(getattr(call.function, 'arguments', None) or '') for call in delta.tool_calls or []
                        if call.function is not None)
                    if received:
                        timing.setdefault('first', time.monotonic())
                        timing['chars'] += received
                    if delta.content:
                        content.append(delta.content)
                    if getattr(delta, 'reasoning_content', None):
                        reasoning.append(delta.reasoning_content)
                    for call in delta.tool_calls or []:
                        slot = calls.setdefault(call.index, {'id': None, 'type': 'function', 'name': '', 'arguments': ''})
                        slot['id'] = call.id or slot['id']
                        # Omitted types on continuation deltas are ordinary. An explicit
                        # different type must not become an executable function call.
                        kind = getattr(call, 'type', None)
                        if kind is not None and kind != 'function':
                            slot['type'] = kind
                        if call.function is not None:
                            slot['name'] += call.function.name or ''
                            slot['arguments'] += call.function.arguments or ''
                finish = choice.finish_reason or finish
    except Exception as error:  # noqa: BLE001 - transport errors surface from the HTTP library mid-stream
        if finish is None:
            raise StreamInterrupted(f'stream interrupted: {type(error).__name__}: {error}', ''.join(content)) from error
        # A single-choice request is complete at its finish frame. Only optional usage / EOF follows.
        timing['trailer_interrupted'] = True
    finally:
        timing['usage'] = usage  # Preserve received accounting even when no complete choice can be returned.
        timing['stream_chars'] = {'content': sum(map(len, content)), 'reasoning': sum(map(len, reasoning)),
            'tool_arguments': sum(len(slot['arguments']) for slot in calls.values())}
        if finish is None and calls:
            timing['interrupted_tool_arguments'] = stream_diagnostics.argument_counts(
                len(calls), (slot['arguments'] for slot in calls.values()))
        with suppress(Exception):  # cleanup cannot invalidate a finish frame or replace a read error
            getattr(stream, 'close', lambda: None)()
    if finish is None:
        raise StreamInterrupted('stream ended without a finish reason', ''.join(content))
    tools = [ChatCompletionMessageToolCall.model_construct(id=slot['id'] or f'call_{index}', type=slot['type'],
        function=Function.model_construct(name=slot['name'], arguments=slot['arguments']))
        for index, slot in sorted(calls.items())]
    message = ChatCompletionMessage.model_construct(role='assistant', content=''.join(content) or None,
        tool_calls=tools or None, **({'reasoning_content': ''.join(reasoning)} if reasoning else {}))
    return ChatCompletion.model_construct(id='stream', object='chat.completion', created=0, model=MODEL,
        choices=[Choice.model_construct(index=0, finish_reason=finish, message=message)], usage=usage)


class StreamInterrupted(RuntimeError):
    """The connection dropped mid-stream, or the stream ended without a finish reason."""

    def __init__(self, message: str, partial: str = ''):
        super().__init__(message)
        self.partial = partial  # text received before the drop; complete file blocks in it are still usable


class ToolsUnsupported(ModelError):
    """The provider rejects function calling."""


class ReasoningRejected(ModelError):
    """The provider rejects reasoning_content in assistant history."""


def _usage_totals():
    return {"calls": 0, "failed": 0, "prompt_tokens": 0, "completion_tokens": 0, "cached_prompt_tokens": 0,
        "cache_unreported_prompt_tokens": 0,
        "reasoning_tokens": 0, "seconds": 0.0, "first_token_seconds": 0.0, "stream_seconds": 0.0,
        "provider_wait_seconds": 0.0}


class Usage:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.totals = _usage_totals()
        self.by_phase = {}
        self.failures_by_phase = {}

    def add(self, usage, seconds: float, failed: bool = False, first_token_after=None, label='', *,
            failure: str = '') -> None:
        mine = _thread_totals()
        prefix = re.split(r'[:\s]', label, maxsplit=1)[0]
        phase = {'agent':'repair', 'module':'build', 'build':'build', 'vision':'vision',
            'spec':'spec', 'acceptance':'acceptance'}.get(prefix, 'compile' if prefix.startswith('compile-fix') else 'other')
        reported = _usage_fields(usage)
        prompt = reported['prompt_tokens'] or 0
        cached = reported['cached_prompt_tokens']
        output = reported['completion_tokens'] or 0
        reasoning = reported['reasoning_tokens'] or 0
        if failed and not failure:
            failure = 'unspecified'
        with self.lock:
            if failure:
                counts = self.failures_by_phase.setdefault(phase, {})
                counts[failure] = counts.get(failure, 0) + 1
            bucket = self.by_phase.setdefault(phase, {'calls':0, 'calls_without_usage':0,
                'cached_input':0, 'uncached_input':0, 'cache_unreported_input':0, 'output':0, 'reasoning':0})
            bucket['calls'] += 1
            bucket['calls_without_usage'] += int(usage is None)
            if cached is None:
                bucket['cache_unreported_input'] += prompt
            else:
                bucket['cached_input'] += cached
                bucket['uncached_input'] += prompt - cached
            bucket['output'] += output
            bucket['reasoning'] += reasoning  # a subset of output
            for totals in (self.totals, mine):
                totals["calls"] += 1
                totals["failed"] += int(bool(failure))
                totals["seconds"] += seconds
                if first_token_after is not None:
                    totals["first_token_seconds"] += first_token_after
                    totals["stream_seconds"] += seconds - first_token_after
                totals["prompt_tokens"] += prompt
                totals["completion_tokens"] += output
                totals["cached_prompt_tokens"] += cached or 0
                totals["cache_unreported_prompt_tokens"] += prompt if cached is None else 0
                totals["reasoning_tokens"] += reasoning


def provider_wait(delay: float):
    """A local RPM wait or retry backoff, outside the request duration."""
    started = time.monotonic()
    time.sleep(delay)
    seconds = time.monotonic() - started
    with USAGE.lock:
        USAGE.totals["provider_wait_seconds"] += seconds
        _thread_totals()["provider_wait_seconds"] += seconds


# Per-thread totals: a loop's budget must not pay for background work (local sample run 32c8728: the single-agent
# build stopped on budget after two files because concurrent test writing counted against it).
_THREAD = threading.local()


def _thread_totals() -> dict:
    if not hasattr(_THREAD, "totals"):
        _THREAD.totals = _usage_totals()
    return _THREAD.totals


def thread_usage() -> dict:
    """Usage of the model calls made by the current thread."""
    with USAGE.lock:
        return dict(_thread_totals())


def _token_count(value):
    """Invalid optional provider telemetry must not corrupt totals or interrupt recovery."""
    if isinstance(value, str) and re.fullmatch(r'[0-9]+', value):
        try:
            value = int(value)
        except ValueError:
            return None
    return value if type(value) is int and value >= 0 else None


def _reported_reasoning(usage):
    details = getattr(usage, "completion_tokens_details", None)
    count = _token_count(details.get('reasoning_tokens') if isinstance(details, dict)
        else getattr(details, 'reasoning_tokens', None))
    output = _token_count(getattr(usage, 'completion_tokens', None))
    return count if count is not None and output is not None and count <= output else None


def reasoning_tokens(usage) -> int:
    return _reported_reasoning(usage) or 0


def _reported_cache(usage):
    """A valid reported count, including zero; absent or invalid telemetry is unknown."""
    hit = getattr(usage, "prompt_cache_hit_tokens", None)
    if hit is None:
        details = getattr(usage, "prompt_tokens_details", None)
        hit = details.get('cached_tokens') if isinstance(details, dict) else getattr(details, 'cached_tokens', None)
    if hit is None and isinstance(getattr(usage, "model_extra", None), dict):
        hit = usage.model_extra.get("prompt_cache_hit_tokens")
    hit = _token_count(hit)
    prompt = _token_count(getattr(usage, 'prompt_tokens', None))
    return hit if hit is not None and prompt is not None and hit <= prompt else None


def _usage_fields(usage) -> dict:
    return {'prompt_tokens': _token_count(getattr(usage, 'prompt_tokens', None)),
        'completion_tokens': _token_count(getattr(usage, 'completion_tokens', None)),
        'cached_prompt_tokens': _reported_cache(usage), 'reasoning_tokens': _reported_reasoning(usage)}


def cached_tokens(usage) -> int:
    """Known cache hits for budget accounting. The phase report tracks missing cache metadata separately."""
    return _reported_cache(usage) or 0


USAGE = Usage()


class RateLimit:
    """Sliding 60 s window of request starts shared by all threads; retries count as requests too."""
    def __init__(self, per_minute: int) -> None:
        self.per_minute, self.lock, self.starts = per_minute, threading.Lock(), deque()

    def wait(self) -> None:
        while self.per_minute > 0:
            with self.lock:
                now = time.monotonic()
                while self.starts and now - self.starts[0] >= 60:
                    self.starts.popleft()
                if len(self.starts) < self.per_minute:
                    self.starts.append(now)
                    return
                delay = 60 - (now - self.starts[0]) + 0.05
            request_window.check(delay=delay)
            provider_wait(delay)


RATE = RateLimit(REQUESTS_PER_MINUTE)


def _client() -> OpenAI:
    key, base = os.environ.get("OPENAI_API_KEY"), os.environ.get("OPENAI_BASE_URL")
    if not key or not base:
        raise RuntimeError("OPENAI_API_KEY and OPENAI_BASE_URL must be set")
    return OpenAI(api_key=key, base_url=base, timeout=REQUEST_TIMEOUT, max_retries=0)


_shared: OpenAI | None = None
# Provider compatibility per model (model -> False once rejected), so one model's limits never disable another's.
_reasoning: dict = {}
_effort_rejected: set = set()  # (model, effort) pairs the provider refused; those calls fall back to REASONING
_json_mode: dict = {}
_stream: dict = {}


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
        slow_retries: int = 0, model: str | None = None, thinking: bool = True, effort: str | None = None,
        completed_usage: dict | None = None):
    # Request metadata is separate from cumulative costs, which include retries.
    # Clear before admission so failures cannot leave an earlier response's values.
    if completed_usage is not None:
        completed_usage.clear()
    model = model or MODEL
    effort = REASONING if not effort or (model, effort) in _effort_rejected else effort
    options = {"model": model, "messages": messages, "max_tokens": max_tokens or MAX_OUTPUT_TOKENS}
    if tools:
        options['tools'] = tools
    if json_mode and _json_mode.get(model, True):
        options["response_format"] = {"type": "json_object"}
    if thinking and _reasoning.get((model, True), True):
        options.update(reasoning_effort=effort, extra_body={"thinking": {"type": "enabled"}})
    elif not thinking and _reasoning.get((model, False), True):
        options.update(extra_body={"thinking": {"type": "disabled"}})
    if _stream.get(model, STREAM):
        options.update(stream=True, stream_options={"include_usage": True})
    response = failure = None
    partial = ''
    retries, slow, attempt, replays = 0, slow_retries, 0, 0
    while True:
        attempt += 1
        request_window.check(partial)
        generation = network.before_request()
        request_window.check(partial)
        try:
            RATE.wait()  # outside request timing, so a local rate wait is not a slow failure
        except request_window.Closed as closed:
            # The shared limiter has no response state; preserve this caller's latest prefix.
            closed.partial = partial
            raise
        request_window.check(partial)  # a network/rate wait may have consumed the request window
        if timeout is not None:
            # Foreground phases supply a live clock. Refresh after waits and on every retry;
            # ordinary callers retain their fixed timeout and in-flight responses remain usable.
            options['timeout'] = timeout() if callable(timeout) else timeout
        started, timing = time.monotonic(), {}
        received_usage = None
        try:
            raw = client().chat.completions.create(**options)
            response = raw if hasattr(raw, 'choices') else _collect(raw, timing)
            if response.choices:
                choice = response.choices[0]
                message = getattr(choice, 'message', None)
                if getattr(choice, 'finish_reason', None) is None and getattr(message, 'tool_calls', None):
                    received_usage = response.usage
                    calls = message.tool_calls
                    if isinstance(calls, list):
                        timing['interrupted_tool_arguments'] = stream_diagnostics.argument_counts(len(calls),
                            (getattr(getattr(call, 'function', None), 'arguments', None) for call in calls))
                    raise StreamInterrupted('tool call response has no finish reason', getattr(message, 'content', '') or '')
            if not _empty(response):
                break
            seconds = time.monotonic() - started
            USAGE.add(response.usage, seconds, failure='empty_response', label=label)
            _record_failed_usage(response.usage, label, attempt, 'empty_response')
            # Tool sessions already have bounded cut-off recovery. Give an isolated empty reply one quick retry.
            if retries >= (1 if tools else MAX_RETRIES):
                reason = 'provider returned an empty response after retries'
                log.record('model_error', label=label, error=reason, **_timing(started, timing))
                log.info(f'{label}: {reason}')
                raise CapacityError(f'{label}: {reason}', partial)
            retries, reason, error = retries + 1, 'empty response', None
            delay = _backoff(retries)
        except (OpenAIError, StreamInterrupted) as caught:
            error, seconds = caught, time.monotonic() - started
            if isinstance(error, StreamInterrupted) and error.partial:
                partial = error.partial  # an empty retry must not erase already delivered source
            status = getattr(error, 'status_code', None)
            kind = f'http_{status}' if status is not None else type(error).__name__
            if received_usage is None:
                received_usage = timing.get('usage')
            USAGE.add(received_usage, seconds, failure=kind, label=label)
            _record_failed_usage(received_usage, label, attempt, kind)
            if 'interrupted_tool_arguments' in timing:
                with suppress(Exception):
                    log.record('model_interrupted_tool_arguments', label=label, attempt=attempt,
                        **timing['interrupted_tool_arguments'])
            if isinstance(error, (APIConnectionError, StreamInterrupted)) and network.recovered(generation):
                if replays >= MAX_RECONNECT_REPLAYS:
                    raise CapacityError(f'{label}: connection repeatedly lost during this request', partial) from error
                replays += 1
                continue  # Replay this request with its original messages. No tool has been dispatched.
            reason = f'provider error {status if status is not None else type(error).__name__}'
            limit = MAX_RETRIES + (3 if status == 429 else 0)
            if retries < limit and _transient(error, seconds):
                retries += 1
                delay = _backoff(retries, error)
            elif slow and _capacity(error):
                slow, delay = slow - 1, SLOW_RETRY_DELAY
                if thinking and not tools and 'reasoning_effort' in options:
                    # An indivisible test-writing unit already gets this retry. Give
                    # its executable output more of the next stream's time budget.
                    thinking = False
                    options.pop('reasoning_effort')
                    if _reasoning.get((model, False), True):
                        options['extra_body'] = {'thinking': {'type': 'disabled'}}
                    else:
                        options.pop('extra_body', None)
                    reason += ' (retry without thinking)'
            else:
                failure = error
                break
        request_window.check(partial, delay=delay)
        log.record('model_retry', label=label, attempt=attempt, delay=round(delay, 1), seconds=round(seconds, 1),
            reason=reason, error=str(error)[:500] if error else None, **_timing(started, timing))
        log.info(f'{label}: {reason} after {seconds:.0f}s{_received(started, timing)}; retrying in {delay:.1f}s')
        provider_wait(delay)
    if failure is not None:
        error = failure
        def retry_options(next_effort=effort):
            try:
                return _complete(messages, label, json_mode, max_tokens, tools, timeout, slow,
                    model, thinking, next_effort, completed_usage=completed_usage)
            except request_window.Closed as closed:
                # An option fallback can be denied after an earlier stream yielded source.
                # Keep the latest nonempty response, without joining independent replies.
                if not closed.partial:
                    closed.partial = partial
                raise
        if _proxy_connection_reset(error):
            log.record('model_error', label=label, error=str(error), **_timing(started, timing))
            log.info(f'{label}: upstream connection reset; returning to caller for bounded recovery')
            raise CapacityError(f'{label}: upstream connection reset', partial) from error
        bad_request = getattr(error, 'status_code', None) in {400, 422}
        if getattr(error, 'status_code', None) in {400, 413, 422} and re.search(
                r'context[_ -](?:length|window)|prompt.{0,40}too long|too many input tokens', str(error), re.I):
            log.record('model_error', label=label, error=str(error))
            raise ContextOverflow(f'{label}: {error}') from error
        if tools and bad_request and ('reasoning_content' in str(error).lower() or
                any(word in str(error).lower() for word in ('tools', 'function calling', 'tool_choice'))):
            kind = ReasoningRejected if 'reasoning_content' in str(error).lower() else ToolsUnsupported
            log.record('model_error', label=label, error=str(error))
            raise kind(str(error)) from error
        if bad_request and options.get("stream") and re.search(r'\bstream(?:ing|_options)?\b', str(error), re.I):
            _stream[model] = False  # a provider without streaming still works, just without its benefit
            return retry_options()
        rejected = getattr(error, "status_code", None) in {400, 422} and any(
            word in str(error).lower() for word in ("reasoning", "thinking"))
        if rejected and thinking and effort != REASONING:
            _effort_rejected.add((model, effort))  # try the default effort before giving up thinking
            log.record('model_retry', label=label, reason=f'reasoning effort {effort} rejected', error=str(error)[:300])
            return retry_options(None)
        if rejected and _reasoning.get((model, thinking), True):
            _reasoning[model, thinking] = False
            return retry_options()
        if getattr(error, "status_code", None) in {400, 422} and "response_format" in options:
            _json_mode[model] = False
            return retry_options()
        log.record("model_error", label=label, error=str(error), **_timing(started, timing))
        log.info(f"model {label} failed after {time.monotonic() - started:.0f}s{_received(started, timing)}: "
            f"{log.one_line(error, 200)}")
        if _capacity(error):
            raise CapacityError(f'{label}: proxy capacity/timeout: {error}', partial) from error
        raise ModelError(f"{label}: request failed: {error}") from error
    seconds = time.monotonic() - started
    first = timing.get('first')
    USAGE.add(response.usage, seconds, first_token_after=first - started if first is not None else None, label=label)
    choice = response.choices[0] if response.choices else None
    usage = response.usage
    reported = _usage_fields(usage)
    if completed_usage is not None:
        completed_usage.update(reported)
    completion, reported_cache = reported['completion_tokens'], reported['cached_prompt_tokens']
    log.record("model_call", label=label, model=model, seconds=round(seconds, 2),
        thinking_request=options.get("extra_body", {}).get("thinking", {}).get("type", "provider_default"),
        output_limit=options["max_tokens"],
        **reported,
        finish=getattr(choice, "finish_reason", None), trailer_interrupted=timing.get('trailer_interrupted', False),
        **_timing(started, timing))
    speed = f" {completion / max(.1, started + seconds - first):.0f} tok/s" if first and completion else ""
    log.info(f"model {label} {seconds:.0f}s" + (f" (first token {first - started:.0f}s)" if first else "")
        + f" in {log.tokens(reported['prompt_tokens'])} (cached {log.tokens(reported_cache) if reported_cache is not None else 'unknown'})"
        + f" out {log.tokens(completion)} (reasoning {log.tokens(reasoning_tokens(usage) if usage else 0)}){speed}"
        + f" {getattr(choice, 'finish_reason', None)}")
    return choice


def _record_failed_usage(usage, label: str, attempt: int, failure: str):
    if usage is not None:
        log.record('model_failed_usage', label=label, attempt=attempt, failure=failure, **_usage_fields(usage))


def _timing(started: float, timing: dict) -> dict:
    first = timing.get('first')
    return {'first_token_seconds': round(first - started, 2) if first else None, 'received_chars': timing.get('chars'),
        **({'stream_chars': timing['stream_chars']} if 'stream_chars' in timing else {})}


def _received(started: float, timing: dict) -> str:
    """Whether a failed stream was still queued or broke while generating."""
    if not timing.get('first'):
        return ' (no token received)' if 'chars' in timing else ''
    return f" (first token {timing['first'] - started:.0f}s, {timing['chars']} characters received)"


CUT_OFF_ATTEMPTS = 2  # extra JSON attempts after cut-off replies, beyond the validation repairs


def ask_json(system: str, user: str, label: str, validate=None, attempts: int = 3, model: str | None = None,
        thinking: bool = True) -> dict:
    """Ask for a JSON object; parse or validation errors are sent back for repair."""
    messages = [{"role": "system", "content": system.rstrip() + "\n" + JSON_RULE},
        {"role": "user", "content": user}]
    error, cut_offs = None, 0
    for attempt in range(1, attempts + CUT_OFF_ATTEMPTS + 1):
        if attempt - cut_offs > attempts:
            break
        try:
            choice = _complete(messages, f"{label} #{attempt}", slow_retries=0 if thinking else 1, model=model,
                thinking=thinking)
        except (CapacityError, StreamInterrupted) as caught:
            # A cut-off reply is not resent as is: without reasoning the same JSON is about a third as long.
            cut_offs, error = cut_offs + 1, caught
            log.record("json_cut_off", label=label, attempt=attempt, thinking=thinking, error=str(caught)[:300])
            log.info(f"{label}: reply cut off ({caught}); retrying" + (" without reasoning" if thinking else ""))
            if cut_offs > CUT_OFF_ATTEMPTS:
                break
            thinking = False
            continue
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
            # The whole previous object: a truncated one makes the model rewrite it and add new mistakes.
            messages = [*messages[:2], {"role": "assistant", "content": content[:JSON_REPAIR_CHARS]},
                {"role": "user", "content": f"Your previous response was rejected: {caught}\n"
                    "Return the complete corrected JSON object."}]
    raise ModelError(f"{label}: no acceptable response after {attempts} attempts: {error}")


def ask_text(system: str, user, label: str, parse, attempts: int = 2, preserve_partial: bool = False, max_tokens=None,
        slow_retries: int = 0, parse_direct=None, parse_capped=None, thinking: bool = True):
    """Ask for free text (e.g. file blocks); `parse` raises ValueError to request a repair."""
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    error = None
    for attempt in range(1, attempts + 1):
        direct = parse_direct is not None and attempt == 1 and attempts > 1
        use_thinking = thinking and not direct
        try:
            choice = _complete(messages, f"{label} #{attempt}", json_mode=False,
                max_tokens=max_tokens if use_thinking else min(max_tokens or MAX_OUTPUT_TOKENS, 8192),
                slow_retries=slow_retries, thinking=use_thinking)
        except (CapacityError, request_window.Closed) as capacity:
            capacity.direct_draft = direct
            # A broken 15-minute stream lost two whole modules on full prestashop c2dbad5266ca. Keep its
            # complete file blocks, as for a truncated answer; the caller then asks only for what is missing.
            if preserve_partial and capacity.partial:
                try:
                    parse(capacity.partial)
                except ValueError:
                    pass
            raise
        content = (choice.message.content or "") if choice else ""
        if direct and choice is not None and choice.finish_reason == "length":
            error = DirectDraftLimit(f"{label}: direct draft reached its output limit", content)
            error.direct_draft = True
            raise error
        try:
            if choice is not None and choice.finish_reason == "length" and not preserve_partial:
                if parse_capped is not None:
                    return parse_capped(content, attempt < attempts)
                raise ValueError("The response was truncated; split large files and keep code concise")
            return parse_direct(content) if direct else parse(content)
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
    raise ModelError(f"{label}: no acceptable response after {attempts} attempts: {error}") from error


def usage_summary() -> dict:
    with USAGE.lock:
        return {**USAGE.totals, 'tokens_by_phase': {k: dict(v) for k, v in USAGE.by_phase.items()},
            'failed_attempts_by_phase': {k: dict(v) for k, v in USAGE.failures_by_phase.items()}}
