"""Verify the submission zip keeps the agent entry point and rejects secrets or local artifacts."""

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
import zipfile

from scripts import package_agent


def commit_all(repo: Path) -> None:
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.com",
        "commit", "-q", "-m", "test"], check=True)


class PackageAgentTest(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        files = {
            "main.py": "print('agent')\n",
            "requirements.txt": "openai\n",
            ".env.example": "OPENAI_API_KEY=\n",
            ".gitattributes": "/docs export-ignore\n/tests export-ignore\n",
            "infrastructure/compiler.py": "STAGES = ()\n",
            "docs/PLAN.md": "# Plan\n",
            "tests/test_x.py": "\n",
        }
        for name, content in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        commit_all(self.repo)

    def zip_with(self, files: dict[str, bytes]) -> Path:
        archive = self.root / "custom.zip"
        with zipfile.ZipFile(archive, "w") as bundle:
            for name, content in files.items():
                bundle.writestr(name, content)
        return archive

    def test_archive_keeps_entry_point_and_drops_export_ignored_paths(self):
        archive = package_agent.build_archive(self.repo, "HEAD", self.root / "dist")
        with zipfile.ZipFile(archive) as bundle:
            names = set(bundle.namelist())
        self.assertIn("main.py", names)
        self.assertIn("requirements.txt", names)
        self.assertIn("infrastructure/compiler.py", names)
        self.assertFalse(any(name.startswith(("docs/", "tests/")) for name in names))
        self.assertEqual(package_agent.check_archive(archive), [])

    def test_untracked_env_file_never_enters_archive(self):
        (self.repo / ".env").write_text("OPENAI_API_KEY=placeholder\n")
        archive = package_agent.build_archive(self.repo, "HEAD", self.root / "dist")
        with zipfile.ZipFile(archive) as bundle:
            self.assertNotIn(".env", bundle.namelist())

    def test_check_reports_missing_entry_point(self):
        archive = self.zip_with({"agent/main.py": b"", "requirements.txt": b""})
        self.assertIn("missing main.py at the zip root", package_agent.check_archive(archive))

    def test_check_rejects_env_files_and_local_artifacts(self):
        archive = self.zip_with({"main.py": b"", "requirements.txt": b"", ".env": b"",
            "config/.env.local": b"", "outputs/demo/package.json": b"", "x/node_modules/a.js": b""})
        problems = package_agent.check_archive(archive)
        self.assertIn("environment file: .env", problems)
        self.assertIn("environment file: config/.env.local", problems)
        self.assertIn("forbidden path: outputs/demo/package.json", problems)
        self.assertIn("forbidden path: x/node_modules/a.js", problems)

    def test_check_rejects_key_shaped_strings(self):
        archive = self.zip_with({"main.py": b"KEY = 'sk-" + b"a" * 32 + b"'\n", "requirements.txt": b""})
        self.assertEqual(package_agent.check_archive(archive), ["possible API key in main.py"])

    def test_dirty_files_lists_uncommitted_tracked_edits(self):
        self.assertEqual(package_agent.dirty_files(self.repo), [])
        (self.repo / "main.py").write_text("print('changed')\n")
        self.assertEqual(package_agent.dirty_files(self.repo), ["main.py"])


if __name__ == "__main__":
    unittest.main()
