"""Ordered concurrent map that keeps every unit's failure visible to the caller."""

from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context

from arcgen.config import WORKERS


def parallel_map(function, items, workers: int | None = None) -> list:
    """Return results in input order; exceptions are returned, not raised, so peers finish."""
    items = list(items)
    limit = min(workers or WORKERS, len(items))
    if limit <= 1:
        return [_capture(function, item) for item in items]
    with ThreadPoolExecutor(max_workers=limit, thread_name_prefix="arcgen") as executor:
        futures = [executor.submit(copy_context().run, _capture, function, item) for item in items]
    return [future.result() for future in futures]


def _capture(function, item):
    try:
        return function(item)
    except Exception as error:  # noqa: BLE001 - surfaced to the caller as a value
        return error
