"""Deploy an application with an isolated database, seed it, and run unchanged Playwright tests."""

import argparse
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener


PLAYWRIGHT_VERSION = "1.64.1"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=Path, required=True, help="Application copy containing deploy.sh")
    parser.add_argument("--tests", type=Path, required=True, help="Original Playwright test directory (read-only)")
    parser.add_argument("--seed", type=Path, required=True, help="Self-contained .py/.js/.mjs/.cjs script using BASE_URL")
    parser.add_argument("--report", type=Path, help="JSON result path; defaults to <app>/.arc/evaluation.json")
    parser.add_argument("--startup-timeout", type=float, default=300)
    parser.add_argument("--test-timeout", type=float, default=600)
    args = parser.parse_args(argv)
    args.app, args.tests, args.seed = (path.expanduser().resolve() for path in (args.app, args.tests, args.seed))
    if not (args.app / "deploy.sh").is_file():
        parser.error("--app must contain deploy.sh")
    if not args.tests.is_dir() or not any(args.tests.rglob("*.spec.ts")):
        parser.error("--tests must contain Playwright .spec.ts files")
    if not args.seed.is_file() or args.seed.suffix not in {".py", ".js", ".mjs", ".cjs"}:
        parser.error("--seed must be a Python or JavaScript file")
    if args.startup_timeout <= 0 or args.test_timeout <= 0:
        parser.error("Timeouts must be positive")
    args.report = (args.report or args.app / ".arc/evaluation.json").expanduser().resolve()
    return args


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def application_environment(port: int, database: Path) -> dict[str, str]:
    """Keep runtime tools available but do not pass model credentials to generated code."""
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("OPENAI_", "VISUAL_", "MODEL")) and key.lower() != "all_proxy"}
    env.update(PORT=str(port), DATABASE_URL=str(database), BASE_URL=f"http://127.0.0.1:{port}", CI="1")
    return env


def prepare_harness(work: Path, tests: Path, seed: Path) -> None:
    """Install test tooling beside copies, leaving the supplied official test directory untouched."""
    work.mkdir(parents=True, exist_ok=True)
    shutil.copytree(tests, work / "tests")
    shutil.copy2(seed, work / ("seed" + seed.suffix))
    (work / "package.json").write_text(json.dumps({"private": True,
        "devDependencies": {"@playwright/test": PLAYWRIGHT_VERSION}}), encoding="utf-8")
    (work / "playwright.config.cjs").write_text(
        "module.exports = { testDir: './tests', workers: 1, retries: 0, timeout: 30000,\n"
        "  reporter: [['json']], use: { baseURL: process.env.BASE_URL, browserName: 'chromium', headless: true } };\n",
        encoding="utf-8")


def stop_process(process: subprocess.Popen) -> None:
    """Stop the deployment process group, including npm and its child server."""
    try:
        if os.name == "nt":
            process.terminate()
        else:
            os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            process.kill()
        else:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        process.wait(timeout=10)


def run_command(argv: list[str], cwd: Path, env: dict, log, timeout: float) -> int:
    process = subprocess.Popen(argv, cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT,
                               start_new_session=True)
    try:
        return process.wait(timeout=timeout)
    except BaseException:
        stop_process(process)
        raise


def healthy(url: str) -> bool:
    try:
        with build_opener(ProxyHandler({})).open(url, timeout=2) as response:
            return response.status == 200
    except (URLError, TimeoutError, OSError):
        return False


def wait_ready(process: subprocess.Popen, base_url: str, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = process.poll()
        if status is not None:
            raise RuntimeError(f"Application exited during startup with code {status}")
        if healthy(base_url + "/") and healthy(base_url + "/api/health"):
            return
        time.sleep(0.25)
    raise RuntimeError(f"Application did not serve / and /api/health within {timeout:g} seconds")


def test_results(report: dict) -> list[dict]:
    """Flatten nested Playwright suites while retaining each test's first reported error."""
    records = []

    def visit(suite: dict, parents: list[str]) -> None:
        titles = parents + ([suite["title"]] if suite.get("title") else [])
        for spec in suite.get("specs", []):
            for test in spec.get("tests", []):
                attempts = test.get("results", [])
                errors = [error for attempt in attempts
                          for error in (attempt.get("errors") or ([attempt["error"]] if attempt.get("error") else []))]
                status = attempts[-1].get("status", "not_run") if attempts else "not_run"
                records.append({"title": " > ".join(titles + [spec.get("title", "")]),
                    "file": spec.get("file", suite.get("file")), "project": test.get("projectName", ""),
                    "status": status, "passed": status == "passed",
                    "duration_ms": sum(attempt.get("duration", 0) for attempt in attempts),
                    "first_error": errors[0].get("message", str(errors[0])) if errors else None})
        for child in suite.get("suites", []):
            visit(child, titles)

    for suite in report.get("suites", []):
        visit(suite, [])
    return records


def evaluate(args: argparse.Namespace) -> dict:
    """Run one isolated acceptance attempt and always preserve its result and deployment log."""
    started = time.monotonic()
    result = {"status": "SETUP_FAILED", "app": str(args.app), "tests": [], "passed": 0, "total": 0,
              "seed": {"status": "NOT_RUN"}, "startup": {"status": "NOT_RUN"}}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    phase = "SETUP_FAILED"
    try:
        with TemporaryDirectory(prefix="arc-evaluation-") as temporary, \
                args.report.with_suffix(".runner.log").open("w", encoding="utf-8") as runner_log, \
                args.report.with_suffix(".deploy.log").open("w", encoding="utf-8") as deploy_log:
            work = Path(temporary)
            prepare_harness(work, args.tests, args.seed)
            env = application_environment(free_port(), work / "database/app.db")
            result["base_url"] = env["BASE_URL"]
            cli = str(work / "node_modules/@playwright/test/cli.js")
            for command in (["npm", "install", "--ignore-scripts", "--no-audit", "--no-fund"],
                            ["node", cli, "install", "chromium"]):
                if run_command(command, work, env, runner_log, 600):
                    raise RuntimeError("Playwright setup failed; see runner log")
            phase = "STARTUP_FAILED"
            deployment = subprocess.Popen(["bash", "deploy.sh"], cwd=args.app, env=env,
                stdout=deploy_log, stderr=subprocess.STDOUT, start_new_session=True)
            try:
                ready_started = time.monotonic()
                wait_ready(deployment, env["BASE_URL"], args.startup_timeout)
                result["startup"] = {"status": "PASSED", "seconds": round(time.monotonic() - ready_started, 3),
                                     "paths": ["/", "/api/health"]}
                phase = "SEED_FAILED"
                seed_command = [sys.executable if args.seed.suffix == ".py" else "node", str(work / ("seed" + args.seed.suffix))]
                seed_code = run_command(seed_command, work, env, runner_log, 120)
                result["seed"] = {"status": "PASSED" if seed_code == 0 else "FAILED", "exit_code": seed_code}
                if seed_code:
                    raise RuntimeError("Seed script failed; official tests were not run")
                phase = "TEST_RUNNER_FAILED"
                env["PLAYWRIGHT_JSON_OUTPUT_NAME"] = str(work / "playwright-results.json")
                code = run_command(["node", cli, "test", "--config", "playwright.config.cjs"],
                                   work, env, runner_log, args.test_timeout)
                raw_path = Path(env["PLAYWRIGHT_JSON_OUTPUT_NAME"])
                raw = json.loads(raw_path.read_text(encoding="utf-8-sig"))
                shutil.copy2(raw_path, args.report.with_suffix(".playwright.json"))
                result["tests"] = test_results(raw)
                result["total"] = len(result["tests"])
                result["passed"] = sum(item["passed"] for item in result["tests"])
                result["runner_errors"] = raw.get("errors", [])
                result["playwright_exit_code"] = code
                result["status"] = "PASSED" if (code == 0 and result["total"] > 0
                    and result["passed"] == result["total"] and not result["runner_errors"]) else "TESTS_FAILED"
            finally:
                stop_process(deployment)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        result.update(status=phase, error=str(error))
    finally:
        result["seconds"] = round(time.monotonic() - started, 3)
        args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def main(argv: list[str] | None = None) -> int:
    result = evaluate(parse_args(argv))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "PASSED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
