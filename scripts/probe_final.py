"""Run a local development control on a disposable copy of a sealed final application."""

import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from final_input import archive_files, evidence, fixed_final, host
from arcgen import cold_repair


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('selection', type=Path, help='Selection with a matching local .cjs adapter')
    parser.add_argument('--harness', type=Path, required=True, help='Trusted installed Playwright harness')
    args = parser.parse_args()
    selection = args.selection.resolve()
    adapter = selection.with_suffix('.cjs')
    if (adapter.parent != host.ROOT / 'benchmarks/stage-evaluation' or not adapter.is_file()
            or adapter.resolve() != adapter):
        raise ValueError('Missing local control adapter')
    adapter_hash = host.data_hash(adapter)
    case = evidence.document(selection.parent, selection.name)
    archive, packet, _ = fixed_final(case)
    files = archive_files(archive, packet['runtime'], directories=True)
    env = host.environment()
    with TemporaryDirectory(prefix='arc-final-probe-') as temp:
        root = Path(temp).resolve()
        profile = host.sandbox(root)
        for name, (raw, mode) in files.items():
            path = root / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(raw)
            path.chmod(mode)
        runtime = cold_repair.admit(root, packet)
        for command in [['npm', 'ci', '--offline', '--include=dev', '--include=optional', '--no-audit', '--no-fund'],
                        ['npm', 'run', 'build']]:
            result = subprocess.run([*profile, *command], cwd=root, env=env, text=True, capture_output=True, timeout=180)
            if result.returncode:
                raise RuntimeError((result.stdout + result.stderr)[-2000:])
        runtime.verify(root)
        if evidence.index(cold_repair.app_files(root, runtime.fixed)) != packet['app']:
            raise ValueError('Deployment changed sealed application source')
        port = host.free_port()
        url = f'http://127.0.0.1:{port}'
        deploy_env = dict(env, PORT=str(port), DATABASE_URL=str(root / '.arcgen/baseline.db'))
        (root / '.arcgen').mkdir(exist_ok=True)
        with (root / '.arcgen/probe.log').open('w') as log:
            server = subprocess.Popen([*profile, 'node', 'backend/dist/server.js'], cwd=root,
                env=deploy_env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            host.wait_ready(server, url, 25)
            host.verify_deployment_socket(server, port)
            result = subprocess.check_output(['node', adapter, url, args.harness.resolve()],
                                             cwd=adapter.parent, env=env, timeout=100)
        finally:
            host.stop_process(server)
        if adapter_hash != host.data_hash(adapter):
            raise ValueError('Local adapter changed during observation')
        print(json.dumps(dict(measurement_kind='local-development-control', app_sha256=case['app_sha256'],
                              adapter_sha256=adapter_hash,
                              observations=json.loads(result)), indent=2))


if __name__ == '__main__':
    main()
