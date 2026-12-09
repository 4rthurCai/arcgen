"""One optional source-ordered build diagnostic, independent of repair scores."""

import ast
import json
import re
import time
from urllib.parse import urlsplit

from arcgen import acceptance, log, source_copy

SECONDS = 60
# Leave time for a normal model turn, in addition to the build's existing repair reserve.
MIN_REMAINING = SECONDS + 60
_STRING = r'''(?:"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')'''
_ROLE = re.compile(r'getByRole\(\s*(' + _STRING + r')\s*,\s*\{\s*name:\s*(' + _STRING + r')')
_OPERATION = re.compile(r'^(?:click|dblclick|check|uncheck|fill|press|selectOption|navigate|reload|'
                        r'to[A-Z][A-Za-z]+)$', re.I)


def selection(tree, generated):
    """Select from the final listed inventory, never from reports or application contents."""
    ids = [s['id'] for node in tree.nodes.values() for s in node.scenarios]
    missing = generated.get('unlisted', [])
    if (not isinstance(missing, list) or any(not isinstance(sid, str) for sid in missing)
            or len(set(ids)) != len(ids) or len(set(missing)) != len(missing)
            or not set(missing) <= set(ids) or generated.get('scenarios') != len(ids)
            or generated.get('listed') != len(ids) - len(missing)):
        return []
    return [sid for sid in ids if sid not in set(missing)][:2]


def _path(value, origin=None):
    try:
        url = urlsplit(value)
        # The local suite always uses a loopback application server.
        if (url.scheme not in ('http', 'https') or url.hostname not in ('localhost', '127.0.0.1')
                or url.username or url.password or (origin and (url.scheme, url.netloc) != origin)):
            return None
        return (url.scheme, url.netloc), url.path[:200]
    except (ValueError, TypeError):
        return None


def evidence(tree, result, ids):
    """Only public identities and browser observations; omit draft titles/steps/errors/codeframes."""
    names = {(item.get('role'), item.get('name')) for item in source_copy.catalog(tree).values()}
    trusted = _path(result.get('_app_origin', ''))

    def controls(target):
        found = []
        for match in _ROLE.finditer(str(target)[:500]):
            try:
                pair = tuple(ast.literal_eval(value) for value in match.groups())
            except (SyntaxError, ValueError):
                continue
            if pair in names and pair not in found:
                found.append(pair)
        return [{'role': role, 'name': name} for role, name in found[:3]]

    failures = []
    for title, row in result['tests'].items():
        sid = title.partition(' ')[0]
        if sid not in ids or row.get('passed'):
            continue
        item = {'source_scenario': sid}
        point = row.get('failed_operation') or {}
        op = point.get('operation', '')
        if isinstance(op, str) and _OPERATION.fullmatch(op):
            item['operation'] = op
        if targets := controls(point.get('target', '')):
            item['source_controls'] = targets
        previous = [controls(action.get('target', '')) for action in row.get('previous_actions', [])[-2:]]
        if any(previous):
            item['previous_source_controls'] = [targets for targets in previous if targets]
        page = _path(row.get('url', ''), trusted[0]) if trusted else None
        if page:
            item['page_path'] = page[1]
            requests = []
            for request in row.get('apiErrors', []):
                status = request.get('status')
                method = request.get('method')
                path = _path(request.get('url', ''), page[0])
                if (path and method in ('GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS')
                        and type(status) is int and 400 <= status <= 599):
                    requests.append({'method': method, 'path': path[1], 'status': status})
            if requests:
                item['app_requests'] = requests[-3:]
            errors = []
            for error in row.get('documentErrors', []):
                if not isinstance(error, dict) or error.get('origin') != f'{page[0][0]}://{page[0][1]}':
                    continue
                route, message = error.get('route'), error.get('message')
                if not isinstance(route, str) or not route.startswith('/') or not isinstance(message, str):
                    continue
                location = _path(error['origin'] + route, page[0])
                if not location:
                    continue
                # Trim URL state and stack details; arbitrary app messages remain observations, not causes.
                message = message.split('\n    at ', 1)[0][:1000]
                message = re.sub(r'(?:https?|file)://\S+', '<url>', message)
                message = re.sub(r'[?#][^\s\"\'<>]*', '<url-state>', message)
                message = re.sub(r'[\x00-\x20\x7f]+', ' ', message).strip()[:400]
                entry = {'path': location[1], 'message': message}
                if message and entry not in errors:
                    errors.append(entry)
                if len(errors) == 2:
                    break
            if errors:
                item['page_errors'] = errors
        # These are observed accessibility rows, not locator strings or a test's expected values.
        aria = row.get('aria', '') if page else ''
        if isinstance(aria, str):
            visible = '\n'.join(line for line in aria.splitlines() if re.match(r'^\s*- [a-z]', line))[:1600]
            if visible:
                item['observed_page_excerpt'] = visible
        failures.append(item)
    return log.scrub(json.dumps(failures, ensure_ascii=False))


class Probe:
    def __init__(self, future, capture):
        self.future, self.capture = future, capture
        self.note = None
        self.report = {'status': 'not_attempted', 'feedback_enqueued': False, 'feedback_response_received': False}

    def maybe_run(self, state, memory, step, remaining):
        ready = any(memory.get(key) == state.revision for key in ('browsed_at', 'built_for_probe_at'))
        if (self.report['status'] != 'not_attempted' or self.future is None or not self.future.done()
                or not ready or state.placeholders()
                or remaining() < MIN_REMAINING):
            return None
        self.report.update(status='preparing', step=step, revision=state.revision)
        started = time.monotonic()
        try:
            generated = self.future.result()  # done() above: never wait for test writers.
            ids = selection(state.tree, generated)
            if not ids:
                self.report.update(status='unavailable', reason='no_verified_selection')
                return None
            self.report['source_scenarios'] = ids
            context = {'trigger': 'build-probe', 'build_step': step, 'source_revision': state.revision}
            if self.capture is None:
                self.report.update(status='unavailable', reason='missing_boundary_handler')
                return None
            captured = self.capture(context)
            self.report['capture'] = captured
            if captured.get('status') not in ('captured', 'not_requested'):
                self.report.update(status='unavailable', reason='boundary_unavailable')
                return None
            if remaining() < MIN_REMAINING:
                self.report.update(status='unavailable', reason='deadline_after_capture')
                return None
            result = acceptance.probe(state.output, state.tree, ids, timeout=SECONDS)
            if not acceptance.completed_report(result):
                self.report.update(status='unverified', reason='incomplete_probe')
                return None
            self.report.update(status='completed', passed=result['passed'], total=result['total'])
            if result['passed'] == result['total']:
                return None
            note = ('Early source-scenario diagnostic on this build revision (a subset, not a full-suite score). '
                    'Check the actual Given, action and outcome in the original source before changing behavior. '
                    'A failure may be incomplete implementation or a mistaken authored check. Continue building '
                    'the entire application; normal full-suite feedback still follows. Browser observations:\n'
                    + evidence(state.tree, result, ids))
            self.report['feedback_enqueued'] = True
            self.note = note
            return note
        except Exception as error:  # A diagnostic must not abort compilation or leak raw test errors.
            self.report.update(status='unavailable', reason=type(error).__name__)
            return None
        finally:
            self.report['seconds'] = round(time.monotonic() - started, 3)
            log.record('build_probe', **self.report)
            log.info('early build diagnostic: ' + self.report['status'])
