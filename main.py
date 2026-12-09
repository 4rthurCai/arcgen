"""ARC-Bench entry point; default compilation exits 0, local measurement admission fails closed."""

import argparse
import os
import sys
import traceback
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("requirements_dir", type=Path)
    parser.add_argument("--output-dir", type=Path, default=Path("output"))
    parser.add_argument("--build-only", action="store_true",
                        help="Local measurement: stop after generation/build, without authoring tests or repairing")
    args = parser.parse_args(argv)
    for key in ("all_proxy", "ALL_PROXY"):
        if os.environ.get(key, "").startswith("socks"):
            os.environ.pop(key)  # httpx cannot use socks proxies without extra packages
    try:
        from arcgen import pipeline
        options = {"build_only": True} if args.build_only else {}
        report = pipeline.run(args.requirements_dir.resolve(), args.output_dir.resolve(), **options)
        usage = dict(report.get('usage') or {})
        for phase, counts in usage.pop('tokens_by_phase', {}).items():
            print(f"[arcgen] tokens {phase}: {counts}", flush=True)
        print(f"[arcgen] finished in {report.get('elapsed')}s, usage {usage}", flush=True)
    except Exception:  # noqa: BLE001 - a partial application is still deployed and scored
        traceback.print_exc()
        print("[arcgen] compilation ended early; the partial application was kept", flush=True)
        if args.build_only:
            return 1  # Do not let an old report stand in for this local measurement.
    return 0


if __name__ == "__main__":
    sys.exit(main())
