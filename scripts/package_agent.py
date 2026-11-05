"""Build the ARC-Bench submission zip from a committed git ref and check it before upload."""

import argparse
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import zipfile


ROOT = Path(__file__).resolve().parents[1]
REQUIRED = ("main.py", "requirements.txt")
FORBIDDEN_PARTS = {".git", ".venv", "venv", "node_modules", "__pycache__", "output", "outputs", "dist", ".arc"}
ALLOWED_ENV_FILES = {".env.example"}
# Common provider key shapes; a match blocks the upload, since the website injects its own key.
SECRET_PATTERN = re.compile(rb"\bsk-[A-Za-z0-9_-]{20,}")
SIZE_WARNING = 20 * 1024 * 1024


def git(repo: Path, *arguments: str) -> str:
    """Run git in the repository and return stripped stdout, raising on failure."""
    result = subprocess.run(["git", "-C", str(repo), *arguments], capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"git {' '.join(arguments)} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def build_archive(repo: Path, ref: str, output_dir: Path) -> Path:
    """Write <output_dir>/agent-<sha>.zip with the ref's tracked files, honoring export-ignore."""
    sha = git(repo, "rev-parse", "--short", f"{ref}^{{commit}}")
    output_dir.mkdir(parents=True, exist_ok=True)
    archive = output_dir / f"agent-{sha}.zip"
    git(repo, "archive", "--format=zip", "-o", str(archive.resolve()), ref)
    return archive


def check_archive(archive: Path) -> list[str]:
    """Return every reason the zip would be rejected or would leak data; empty means ready."""
    problems = []
    with zipfile.ZipFile(archive) as bundle:
        names = [name for name in bundle.namelist() if not name.endswith("/")]
        for required in REQUIRED:
            if required not in names:
                problems.append(f"missing {required} at the zip root")
        for name in names:
            parts = PurePosixPath(name).parts
            if FORBIDDEN_PARTS.intersection(parts):
                problems.append(f"forbidden path: {name}")
            if parts[-1].startswith(".env") and parts[-1] not in ALLOWED_ENV_FILES:
                problems.append(f"environment file: {name}")
            if SECRET_PATTERN.search(bundle.read(name)):
                problems.append(f"possible API key in {name}")
    return problems


def dirty_files(repo: Path) -> list[str]:
    """List tracked files with uncommitted changes, which git archive would leave out."""
    return git(repo, "diff", "--name-only", "HEAD").splitlines()


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ref", default="HEAD", help="Commit, tag or branch to package (default: HEAD)")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "dist", help="Zip destination (default: dist/)")
    parser.add_argument("--allow-dirty", action="store_true", help="Package even if tracked files have uncommitted edits")
    args = parser.parse_args(argv)
    try:
        dirty = dirty_files(ROOT)
        if dirty and not args.allow_dirty:
            parser.exit(1, "Uncommitted changes would not be packaged; commit them or pass --allow-dirty:\n  "
                + "\n  ".join(dirty) + "\n")
        archive = build_archive(ROOT, args.ref, args.output_dir)
        problems = check_archive(archive)
    except (OSError, RuntimeError, zipfile.BadZipFile) as error:
        parser.exit(1, f"Packaging failed: {error}\n")
    if problems:
        archive.unlink()
        parser.exit(1, "Archive rejected:\n  " + "\n  ".join(problems) + "\n")
    with zipfile.ZipFile(archive) as bundle:
        count = sum(not name.endswith("/") for name in bundle.namelist())
    size = archive.stat().st_size
    print(f"Archive: {archive}\nFiles: {count}\nSize: {size / 1024 / 1024:.2f} MiB")
    if size > SIZE_WARNING:
        print("Warning: archive is larger than 20 MiB; check for unneeded assets.", file=sys.stderr)


if __name__ == "__main__":
    main()
