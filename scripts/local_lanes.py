"""One generation and one cold-repair lane, compatible with legacy exclusive runs."""

from contextlib import contextmanager
import fcntl


@contextmanager
def model_lane(directory, lane, *, blocking=True):
    if lane not in ('generation', 'repair'):
        raise ValueError('Unknown local model lane')
    wait = 0 if blocking else fcntl.LOCK_NB
    # Old workers hold this file exclusively. New workers share it, then take
    # their own exclusive lane. Never overlap an already running legacy job.
    with (directory / '.local-generation.lock').open('a') as legacy:
        fcntl.flock(legacy, fcntl.LOCK_SH | wait)
        with (directory / f'.local-{lane}-lane.lock').open('a') as selected:
            fcntl.flock(selected, fcntl.LOCK_EX | wait)
            yield
