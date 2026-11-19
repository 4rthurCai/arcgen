"""ARC-Bench entry point: python main.py <requirements-dir> --output-dir <out>. Always exits 0."""

import argparse
import os
import sys
import traceback
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("requirements_dir", type=Path)
    parser.add_argument("--output-dir", type=Path, default=Path("output"))
    args = parser.parse_args(argv)
    for key in ("all_proxy", "ALL_PROXY"):
        if os.environ.get(key, "").startswith("socks"):
            os.environ.pop(key)  # httpx cannot use socks proxies without extra packages
    try:
        from arcgen import pipeline
        report = pipeline.run(args.requirements_dir.resolve(), args.output_dir.resolve())
        usage = dict(report.get('usage') or {})
        for phase, counts in usage.pop('tokens_by_phase', {}).items():
            print(f"[arcgen] tokens {phase}: {counts}", flush=True)
        print(f"[arcgen] finished in {report.get('elapsed')}s, usage {usage}", flush=True)
    except Exception:  # noqa: BLE001 - a partial application is still deployed and scored
        traceback.print_exc()
        print("[arcgen] compilation ended early; the partial application was kept", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
