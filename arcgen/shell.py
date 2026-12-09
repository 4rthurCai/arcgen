"""Run model-requested commands in the app directory under the host's sandbox."""

import os
import re
import signal
import subprocess
import threading
import time
from pathlib import Path

from arcgen import log

# Serialize shell calls with the temporary materialization of the locally authored acceptance suite.
LOCK = threading.Lock()
DEFAULT_SECONDS, MAX_SECONDS = 120, 600
OUTPUT_CHARS = 6000
SCRATCH = ".scratch"
BLOCKED = [
    (re.compile(r"\.arc"), "For test evidence use read_file(path, scenario=ID) with the report's "
        ".arcgen/agent/spill/... path, or search(pattern, glob) there."),
    (re.compile(r"\b(?:npm|pnpm|yarn)\s+(?:i|install|add)\b(?:\s+-\S+)*\s+[^-\s&|;]"),
        "The template's dependencies are fixed: no new npm packages."),
    (re.compile(r"\bnpm\s+(?:pkg|uninstall|remove|rm)\b"), "The package files are fixed."),
    (re.compile(r"/proc/|\benviron\b"), "Process environments are not accessible."),
    (re.compile(r"\bnpm\s+run\s+dev\b|--watch\b|\btsc\b[^;&|\n]*\s-w\b"
        r"|(?:^|[;&|(]\s*|\bnpx\s+)vite\s*(?:$|[;&|)]|(?:dev|serve|preview)\b)"),
        "Watchers and dev servers never exit. Build with npm run build and start backend/dist/server.js in the "
        "background within the same command."),
]
SECRET = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|^OPENAI_|^ARC_|^ALL_PROXY$", re.IGNORECASE)
_LINE_FILTER = r'(?:head|tail)(?:[ \t]+(?:-\d+|-n[ \t]*\d+))?'
# Static shell words only. Single-quoted content is literal; double quotes may
# not contain expansions or escapes. Unsupported syntax simply stays unverified.
_FILTER_WORD = r'''(?:'[^'\r\n]*'|"[^"\\$`\r\n]*"|[\w./:-]+)'''
# A dash-leading pattern needs -- even when quoted, otherwise grep may treat it
# as a file-reading option (for example -f/path).
_GREP_WORD = r'''(?!["']?-)''' + _FILTER_WORD
_GREP_FILTER = rf'grep(?:[ \t]+-[EFivn]+)*[ \t]+(?:--[ \t]+{_FILTER_WORD}|{_GREP_WORD})'
_ROOT_BUILD = re.compile(r'npm[ \t]+run[ \t]+build(?:[ \t]+2>&1)?'
    rf'(?:[ \t]*\|[ \t]*(?:{_LINE_FILTER}|{_GREP_FILTER}))*')


def is_root_build(command: str) -> bool:
    """A root build followed only by literal output filters, for the pipefail runner.

    The caller must also require exit 0. This is advisory build bookkeeping, not
    a replacement for the final build, source checks or browser readiness.
    """
    return _ROOT_BUILD.fullmatch(command.strip()) is not None


def environment(output: Path) -> dict:
    """The parent environment without credentials or our settings; temporary files stay in the app root."""
    env = {key: value for key, value in os.environ.items() if not SECRET.search(key)}
    scratch = output / SCRATCH
    (scratch / "tmp").mkdir(parents=True, exist_ok=True)
    env.update(TMPDIR=str(scratch / "tmp"), CI="1", NO_COLOR="1")
    return env


def refused(command: str) -> str:
    return next((reason for pattern, reason in BLOCKED if pattern.search(command)), "")


def _stop(process: subprocess.Popen) -> None:
    """Stop the command's whole process group, including servers it started in the background."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(process.pid, sig)
        except (ProcessLookupError, PermissionError):
            return
        time.sleep(.5 if sig == signal.SIGTERM else 0)


def run(output: Path, command: str, timeout: int | None = None) -> str:
    """Return the exit code and the tail of the combined output."""
    reason = refused(command)
    if reason:
        raise ValueError(reason)
    seconds = max(1, min(MAX_SECONDS, int(timeout or DEFAULT_SECONDS)))
    record = output / ".arcgen" / "shell" / "last.log"
    record.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    with LOCK, record.open("w") as sink:
        # A file, not a pipe: a background server keeps a pipe open and would block the read.
        process = subprocess.Popen(["bash", "-o", "pipefail", "-c", command], cwd=output, env=environment(output), stdin=subprocess.DEVNULL,
            stdout=sink, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            code = process.wait(timeout=seconds)
            note = ""
        except subprocess.TimeoutExpired:
            code, note = 124, f"\n[timed out after {seconds} s; the command and its processes were stopped]"
        finally:
            _stop(process)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
    text = record.read_text(errors="replace")
    log.record("shell", command=command[:300], code=code, seconds=round(time.monotonic() - started, 1))
    if len(text) > OUTPUT_CHARS:
        text = text[:1000] + f"\n[... {len(text) - OUTPUT_CHARS} characters omitted ...]\n" + text[-(OUTPUT_CHARS - 1000):]
    return f"exit {code}{note}\n{text}"
