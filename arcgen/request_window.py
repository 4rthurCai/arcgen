"""Stop admitting model requests without discarding responses already in flight."""

from contextlib import contextmanager
from contextvars import ContextVar

_remaining = ContextVar('model_request_remaining', default=None)


class Closed(RuntimeError):
    def __init__(self, partial=''):
        super().__init__('Model request window ended; retaining completed work')
        self.partial = partial
        self.direct_draft = False


@contextmanager
def scope(remaining):
    token = _remaining.set(remaining)
    try:
        yield
    finally:
        _remaining.reset(token)


def check(partial='', *, delay=0):
    """Require positive request time after a proposed local wait, if scoped."""
    remaining = _remaining.get()
    if remaining is not None and remaining() <= delay:
        raise Closed(partial)
