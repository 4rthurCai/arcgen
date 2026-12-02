"""Wait for the configured gateway during a local run, before replaying an unfinished request."""

import errno
from http.client import HTTPException
import os
import socket
import ssl
import threading
import time
from urllib.parse import urlsplit
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener, getproxies_environment

from arcgen import log

POLL_SECONDS = 15


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def gateway_reachable():
    # Use the same proxy environment as the SDK. No credentials, request body or redirects.
    try:
        base = urlsplit(os.environ.get('OPENAI_BASE_URL', ''))
        if base.scheme not in ('https', 'http') or not base.hostname or base.username or base.password:
            return True  # Let the model client diagnose its configuration.
        request = Request(base._replace(path='/', query='', fragment='').geturl(), method='HEAD')
        with build_opener(ProxyHandler(getproxies_environment()), _NoRedirect()).open(request, timeout=4):
            pass
    except HTTPError as response:
        response.close()  # Any HTTP status proves connectivity.
    except (ValueError, HTTPException):
        return True
    except OSError as error:
        reason = error.reason if isinstance(error, URLError) else error
        if isinstance(reason, ssl.SSLError):
            return True
        return not (isinstance(reason, (socket.gaierror, ConnectionRefusedError))
            or getattr(reason, 'errno', None) in {errno.ENETDOWN, errno.ENETUNREACH, errno.EHOSTUNREACH,
                errno.EHOSTDOWN, errno.ETIMEDOUT} or isinstance(error, URLError) and isinstance(reason, TimeoutError))
    return True


class NetworkWait:
    def __init__(self):
        self.condition = threading.Condition()
        self.checking = False
        self.since = None
        self.total = 0.0
        self.recoveries = 0

    def before_request(self):
        if os.getenv('ARC_WAIT_FOR_NETWORK') != '1':
            return None
        with self.condition:
            self.condition.wait_for(lambda: not self.checking)
            return self.recoveries

    def seconds(self):
        with self.condition:
            return self.total + (0 if self.since is None else time.monotonic() - self.since)

    def recovered(self, generation):
        """One worker probes for all writers. Only a confirmed outage permits a replay."""
        if generation is None:
            return False
        with self.condition:
            self.condition.wait_for(lambda: not self.checking)
            if self.recoveries != generation:
                return True
            self.checking = True
        try:
            if gateway_reachable():
                return False
            with self.condition:
                self.since = time.monotonic()
            log.info('Local gateway unreachable. Holding the current requests until connectivity returns.')
            while True:
                time.sleep(POLL_SECONDS)
                if gateway_reachable():
                    break
            with self.condition:
                duration = time.monotonic() - self.since
                self.total += duration
                self.since = None
                self.recoveries += 1
            log.info(f'Local gateway reachable after {duration:.0f}s. Continuing the current requests.')
            return True
        finally:
            with self.condition:
                self.since = None
                self.checking = False
                self.condition.notify_all()


network = NetworkWait()
