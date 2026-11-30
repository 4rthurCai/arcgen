"""Replay a finished app's own saved suite against the current harness in a disposable directory.

Requires Node 24, the app's locked dependencies in the npm cache and an installed
ARC harness (ARC_TEST_HARNESS or --harness). No model calls or platform requests.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from arcgen import acceptance, browser_check, checks, requirements


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path)
    parser.add_argument("requirements", type=Path)
    parser.add_argument("--harness", type=Path, default=os.getenv("ARC_TEST_HARNESS"))
    parser.add_argument("--grep", help="Playwright test-title regex for a focused replay")
    args = parser.parse_args()
    app = args.app.resolve()
    fixtures = app / ".arcgen"
    harness = (args.harness or fixtures / "harness").resolve()
    package = harness / "node_modules/@playwright/test/package.json"
    if not package.is_file() or not (harness / "browsers").is_dir():
        parser.error("Pass --harness pointing to an installed ARC browser harness.")
    if json.loads(package.read_text())["version"] != browser_check.VERSION:
        parser.error(f"The current agent requires Playwright {browser_check.VERSION}.")
    suite = {f.name: f.read_text() for f in (fixtures / "e2e").glob("*.spec.ts")}
    if not suite:
        parser.error("No saved agent-authored tests in the app's .arcgen/e2e.")
    tree = requirements.load(args.requirements.resolve())
    with tempfile.TemporaryDirectory(prefix="arc-replay-") as temporary:
        work = Path(temporary).resolve()
        def generated_files(directory, names):
            ignored = {"node_modules"}
            if Path(directory) in (app / "frontend", app / "backend"):
                ignored.add("dist")
            if Path(directory) == app / "backend":
                ignored.add("data")
            return ignored.intersection(names)

        for part in ("frontend", "backend"):
            shutil.copytree(app / part, work / part, ignore=generated_files)
        for name in ("package.json", "package-lock.json"):
            shutil.copy2(app / name, work / name)
        code, text = checks.run(
            ["npm", "ci", "--offline", "--include=dev", "--include=optional", "--no-audit", "--no-fund"],
            work, timeout=180,
        )
        if code:
            sys.exit("Offline npm install failed:\n" + text[-1600:])
        acceptance.setup(work)
        for name in ("node_modules", "browsers"):
            (work / ".arcgen/harness" / name).symlink_to(harness / name, target_is_directory=True)
        manifest = fixtures / "acceptance-generation.json"
        if manifest.exists():
            shutil.copy2(manifest, work / ".arcgen" / manifest.name)
        acceptance.suite(work).update(suite)
        report = acceptance.run(work, tree, "archive", grep=args.grep, timeout=900)
        if any(report.get(k) for k in ("build_error", "server_error", "runner_error")):
            return 2
        if report.get("scenario_coverage"):
            print("Archived suite coverage:", json.dumps(report["scenario_coverage"]))
        return int(report["passed"] != report["total"] or bool(report.get("scenario_coverage")))


if __name__ == "__main__":
    sys.exit(main())
