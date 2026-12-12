"""Deterministic checks on the generated project: install, type check, build, start and smoke."""

import json
import os
import re
import signal
import subprocess
import time
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path

from arcgen import log, permission_rules, requirements
from arcgen.config import COMMAND_TIMEOUT

TSC_LINE = re.compile(r"^(?P<path>[^\s(][^(]*)\((?P<line>\d+),(?P<col>\d+)\): error (?P<code>TS\d+): (?P<message>.*)$")


def _environment(extra: dict | None = None) -> dict:
    """Generated code never sees model credentials; socks proxies break npm on some machines."""
    env = {key: value for key, value in os.environ.items()
        if not key.startswith("OPENAI_") and key.lower() != "all_proxy"}
    env.update(extra or {})
    return env


def run(argv: list[str], cwd: Path, timeout: float = COMMAND_TIMEOUT, env: dict | None = None,
        *, input_text: str | None = None) -> tuple[int, str]:
    started = time.monotonic()
    try:
        result = subprocess.run(argv, cwd=cwd, env=_environment(env), capture_output=True, text=True, input=input_text,
            timeout=timeout, check=False)
        code, output = result.returncode, (result.stdout + result.stderr)
    except subprocess.TimeoutExpired as error:
        code, output = 124, f"Timed out after {timeout}s\n{error.stdout or ''}{error.stderr or ''}"
    except OSError as error:
        code, output = 127, str(error)
    log.record("command", argv=argv, cwd=str(cwd), code=code, seconds=round(time.monotonic() - started, 1))
    return code, output


def route_review(output: Path, tree=None, *, edit_keys=None) -> list[str]:
    if not (output / 'backend/src').is_dir() or not (output / 'node_modules/typescript').is_dir():
        return []
    scanner = Path(__file__).with_name('route_review.cjs').resolve()
    args = ['node', str(scanner), str(output.resolve())]
    payload = None
    if tree:
        examples = {'excerpts': requirements.excerpt_examples(tree),
                    'records': requirements.existing_record_values(tree),
                    'permissions': permission_rules.constraints(tree),
                    'localSignOut': permission_rules.local_sign_out(tree),
                    'queryScope': True, 'editKeys': edit_keys is not None}
        args.append('--source-examples')
        payload = json.dumps(examples)
    code, text = run(args, output, timeout=20, input_text=payload)
    if code:
        log.info('Route review unavailable: ' + log.one_line(text[-350:]))
        return []
    result = json.loads(text)
    if edit_keys is not None and isinstance(result, dict):
        edit_keys.update(result['keys'])
        return result['messages']
    return result


# A registry mirror can list a version whose tarball it does not serve yet (full 12306 ed75dfe601e0: rollup 4.68.5
# returned 404). The template's lockfile pins week-old versions; a failed install still gets two more tries.
INSTALL_WAITS = (30, 120)


def npm_install(output: Path, waits=INSTALL_WAITS) -> tuple[int, str]:
    for attempt in range(len(waits) + 1):
        log.info("npm install started" + (f" (attempt {attempt + 1})" if attempt else ""))
        code, text = run(["npm", "install", "--include=dev", "--include=optional", "--no-audit", "--no-fund"], output)
        log.info(f"npm install finished (exit {code})" + ("" if code == 0 else f": ...{log.one_line(text[-300:], 300)}"))
        if code == 0 or attempt == len(waits):
            return code, text[-4000:]
        time.sleep(waits[attempt])
    return code, text[-4000:]


def typecheck(output: Path) -> dict[str, list[str]]:
    """Return {relative file: [errors]} for backend and frontend; non-file errors go under ""."""
    tsc = str(output / "node_modules" / ".bin" / "tsc")
    errors: dict[str, list[str]] = defaultdict(list)
    for project in ("backend", "frontend"):
        code, text = run([tsc, "--noEmit", "-p", f"{project}/tsconfig.json"], output, timeout=300)
        if code == 0:
            continue
        for line in text.splitlines():
            match = TSC_LINE.match(line.strip())
            if match:
                path = match.group("path").strip()
                errors[path].append(f"{path}:{match.group('line')}:{match.group('col')} {match.group('code')} {match.group('message')}")
            elif line.strip() and not line.startswith(" "):
                errors[""].append(line.strip())
    return dict(errors)


def syntax(output: Path, relative: str) -> str:
    """esbuild parse errors of one .ts/.tsx file (what fails the frontend build), '' when it parses or no esbuild."""
    esbuild = output / "node_modules" / ".bin" / "esbuild"
    if not relative.endswith((".ts", ".tsx")) or not esbuild.exists():
        return ""
    code, text = run([str(esbuild), relative, "--log-level=error", "--outfile=/dev/null"], output, timeout=30)
    return "" if code == 0 else text.strip()[-1500:]


def list_order(output: Path, relative: str, content: str) -> str:
    if (not relative.endswith(('.jsx', '.tsx')) or '.map' not in content
            or ('.sort' not in content and '.toSorted' not in content)
            or not (output / 'node_modules/typescript').is_dir()):
        return ''
    code, text = run(['node', str(Path(__file__).with_name('list_order.cjs').resolve()),
        str(output.resolve()), relative], output, timeout=30)
    return text.strip()[:1200] if code == 0 else ''


def runtime_names(output: Path, paths: list[str] | None = None) -> str:
    if not (output / 'frontend/tsconfig.json').is_file() or not (output / 'node_modules/typescript').is_dir():
        return ''
    if paths is not None:
        paths = [p for p in paths if p.startswith('frontend/src/') and p.endswith(('.ts', '.tsx'))]
        if not paths:
            return ''
    code, text = run(['node', str(Path(__file__).with_name('runtime_names.cjs').resolve()),
        str(output.resolve()), *(paths or [])], output, timeout=30)
    if not code and text.strip():
        return 'Runtime source checks found possible page crashes. Fix these references or event reads:\n' + text.strip()[:1400]
    return ''


def listener_review(output: Path, relative: str, content: str) -> list[dict]:
    if 'addEventListener' not in content or 'useEffect' not in content:
        return []
    return listener_reviews(output, [relative])


def listener_reviews(output: Path, paths: list[str]) -> list[dict]:
    # A single program for all selected files. Never include these findings in runtime_names.
    paths = [p for p in paths if p.startswith('frontend/src/') and p.endswith(('.ts', '.tsx'))]
    if (not paths or not (output / 'frontend/tsconfig.json').is_file()
            or not (output / 'node_modules/typescript').is_dir()):
        return []
    code, text = run(['node', str(Path(__file__).with_name('runtime_names.cjs').resolve()),
        str(output.resolve()), '--listener-review', *paths], output, timeout=30)
    if code:
        return []
    try:
        return json.loads(text)
    except ValueError:
        return []


def build(output: Path, timeout=COMMAND_TIMEOUT) -> tuple[int, str]:
    code, text = run(["npm", "run", "build"], output, timeout=timeout)
    return code, text[-6000:]


def page_module_notice(build_log: str) -> str:
    marker = '[plugin page-modules] '
    return next((line.partition(marker)[2].strip()[:450] for line in build_log.splitlines() if marker in line), '')


def _get(url: str, timeout: float = 5) -> tuple[int, str]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=timeout) as response:
            return response.status, response.read(20000).decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read(2000).decode("utf-8", "replace")
    except (urllib.error.URLError, OSError) as error:
        return 0, str(error)


class Server:
    """The built backend serving the built frontend, on a free port with a fresh database."""

    def __init__(self, output: Path, name: str = "check") -> None:
        self.output, self.port = output, 0
        work = output / ".arcgen" / "runtime"
        work.mkdir(parents=True, exist_ok=True)
        self.database, self.log_path = work / f"{name}.db", work / f"{name}.log"
        self.process: subprocess.Popen | None = None
        self.start_failure: dict | None = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self, timeout: float = 60) -> bool:
        self.start_failure = None
        for suffix in ("", "-wal", "-shm"):
            Path(f"{self.database}{suffix}").unlink(missing_ok=True)
        self.port = 0
        with self.log_path.open("w", encoding="utf-8") as stream:
            self.process = subprocess.Popen(["node", "backend/dist/server.js"], cwd=self.output, stdout=stream,
                stderr=subprocess.STDOUT, env=_environment({"PORT": "0", "DATABASE_URL": str(self.database)}),
                start_new_session=True)
        started = time.monotonic()
        deadline = started + timeout
        health_status, health_error, attempts = None, None, 0

        def failed(reason, exit_code):
            self.start_failure = dict(reason=reason, port=self.port or None,
                exit_code=exit_code, health_attempts=attempts, last_health_status=health_status,
                elapsed_seconds=round(time.monotonic() - started, 2))
            if health_error:
                self.start_failure['last_transport_error'] = health_error
            return False
        # The compiler-owned server reports its kernel-assigned port after bind.
        with self.log_path.open("rb") as startup:
            pending = b"\n"
            while (remaining := deadline - time.monotonic()) > 0:
                exit_code = self.process.poll()
                if exit_code is not None:
                    return failed('process_exited', exit_code)
                if not self.port:
                    pending += startup.read(65536)
                    for match in re.finditer(rb"\nApplication listening at http://localhost:([0-9]{1,5})\r?(?=\n)", pending):
                        port = int(match[1])
                        if 0 < port <= 65535:
                            self.port = port
                            break
                    pending = pending[-80:]
                if self.port:
                    health_status, detail = _get(f"{self.url}/api/health", min(2, remaining))
                    attempts += 1
                    # Only transport errors are included, never an HTTP response body.
                    health_error = log.scrub(detail)[:240] if health_status == 0 else None
                    if health_status == 200:
                        exit_code = self.process.poll()
                        return True if exit_code is None else failed('process_exited_after_health', exit_code)
                time.sleep(min(0.1, max(0, deadline - time.monotonic())))
        exit_code = self.process.poll()
        return failed('process_exited' if exit_code is not None else
                      'health_timeout' if self.port else 'port_not_reported', exit_code)

    def log_tail(self, limit: int = 3000) -> str:
        if limit <= 0:
            return ''
        text = self.log_path.read_text(encoding="utf-8", errors="replace")[-limit:] if self.log_path.is_file() else ''
        if self.start_failure:
            text += '\nStartup observation: ' + json.dumps(self.start_failure, ensure_ascii=False)
        return text[-limit:]

    def stop(self) -> None:
        if self.process and self.process.poll() is None:
            os.killpg(self.process.pid, signal.SIGTERM)
            try:
                self.process.wait(10)
            except subprocess.TimeoutExpired:
                os.killpg(self.process.pid, signal.SIGKILL)

    def __enter__(self) -> "Server":
        return self

    def __exit__(self, *_exc) -> None:
        self.stop()


def smoke(output: Path, spec: dict, tree=None) -> dict:
    """Start the built app and probe health, the SPA shell, declared endpoints and page routes."""
    with Server(output, "smoke") as server:
        if not server.start():
            return {"ok": False, "problem": "server did not become healthy", "log": server.log_tail()}
        problems = []
        status, body = _get(f"{server.url}/")
        if status != 200 or 'id="root"' not in body:
            problems.append(f"GET / -> {status}, SPA shell missing")
        for module in spec["modules"]:
            for endpoint in module.get("endpoints") or []:
                if endpoint["method"] == "GET" and ":" not in endpoint["path"]:
                    status, body = _get(server.url + endpoint["path"])
                    if status >= 500 or status == 0:
                        problems.append(f"{module['id']}: GET {endpoint['path']} -> {status} {body[:200]}")
        probe = {}
        if tree is not None and not problems:
            from arcgen import entry
            probe = entry.probe(output, server.url, tree)
            problems.extend(probe.get('entry_problems', []))
        return {"ok": None if probe.get('entry_unavailable') else not problems,
            "problems": problems, "log": server.log_tail() if problems else "", **probe}
