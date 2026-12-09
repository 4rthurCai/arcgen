"""Bounded local lanes, with a separate opt-in build-only experiment slot."""

from contextlib import contextmanager
import fcntl


@contextmanager
def model_lane(directory, lane, *, blocking=True):
    if lane not in ('generation', 'repair', 'build-only'):
        raise ValueError('Unknown local model lane')
    wait = 0 if blocking else fcntl.LOCK_NB
    # An explicitly selected build-only measurement has isolated app/compiler
    # inputs and no author or repair session. Allow one alongside legacy work.
    # Do not change the locks held by already running generation/repair jobs.
    if lane == 'build-only':
        with (directory / '.local-build-only-lane.lock').open('a') as selected:
            fcntl.flock(selected, fcntl.LOCK_EX | wait)
            yield
        return
    # Old workers hold this file exclusively. New workers share it, then take
    # their own exclusive lane. Never overlap an already running legacy job.
    with (directory / '.local-generation.lock').open('a') as legacy:
        fcntl.flock(legacy, fcntl.LOCK_SH | wait)
        with (directory / f'.local-{lane}-lane.lock').open('a') as selected:
            fcntl.flock(selected, fcntl.LOCK_EX | wait)
            yield
