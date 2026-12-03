"""Exercise the local Linux wrapper's browser probe and real process shutdown."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import threading
import unittest
import uuid


ROOT = Path(__file__).resolve().parents[1]
IMAGE = 'mcr.microsoft.com/playwright:v1.57.0-noble'


@unittest.skipUnless(os.getenv('ARC_LINUX_TESTS') == '1', 'uses cached Linux Chromium')
class UpstreamGraderTest(unittest.TestCase):
    def test_browser_probe_and_runner_exit(self):
        modules = Path(os.environ['ARC_TEST_UPSTREAM_MODULES']).resolve()
        self.assertEqual(json.loads((modules / '@playwright/test/package.json').read_text())['version'], '1.57.0')
        subprocess.run(['docker', 'image', 'inspect', IMAGE], check=True, stdout=subprocess.DEVNULL)
        for health, runner_exit, expected_exit in [(200, 0, 0), (200, 1, 1), (503, 0, 2)]:
            with self.subTest(health=health, runner_exit=runner_exit), TemporaryDirectory() as temporary:
                visited = []

                class Handler(BaseHTTPRequestHandler):
                    def do_GET(self):
                        visited.append(self.path)
                        self.send_response(health)
                        self.end_headers()
                        self.wfile.write(b'health probe')

                    def log_message(self, *_):
                        pass

                server = ThreadingHTTPServer(('0.0.0.0', 0), Handler)
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                kit = Path(temporary)
                (kit / 'node_modules').mkdir()
                (kit / 'run-tests.cjs').write_text(
                    "console.log(JSON.stringify({runner:process.argv.slice(2)}));\n"
                    f'process.exitCode = {runner_exit};\n')
                name = 'arc-grader-probe-' + uuid.uuid4().hex[:12]
                try:
                    result = subprocess.run(['docker', 'run', '--rm', '--pull=never', '--name', name,
                        '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges', '--shm-size=512m',
                        '-v', f'{kit}:/grader:ro', '-v', f'{modules}:/grader/node_modules:ro',
                        '-v', f'{ROOT / "scripts/upstream_grader.cjs"}:/run.cjs:ro', '-w', '/grader',
                        '-e', f'APP_PORT={server.server_port}', '-e', 'ARC_TASK=sheet',
                        IMAGE, 'node', '/run.cjs'], capture_output=True, text=True, timeout=30)
                    self.assertEqual(result.returncode, expected_exit, result.stderr + result.stdout)
                    self.assertIn('/api/health', visited)
                    if health == 200:
                        record = json.loads(result.stdout.strip())
                        self.assertEqual(record['runner'][0], 'arc-bench/sheet/tests')
                        self.assertIn('--reporter=json', record['runner'])
                        self.assertIn('--output=/result/artifacts', record['runner'])
                    else:
                        self.assertNotIn('"runner"', result.stdout)
                finally:
                    try:
                        subprocess.run(['docker', 'rm', '-f', name], stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, timeout=10)
                    finally:
                        server.shutdown()
                        server.server_close()
                        thread.join(5)
