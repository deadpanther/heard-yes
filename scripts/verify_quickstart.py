#!/usr/bin/env python3
"""Verify a committed source export, hostile synthetic settings, preservation and cleanup."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import platform
import re
import signal
import socket
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

from dev import DemoInterrupted, handling_signals, interrupted

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = {
    'backend/.env': 'OPENAI_API_KEY=synthetic-ignore-this\nEHR_BACKEND=fhir\nFHIR_BASE_URL=https://never-contact.invalid\n',
    'frontend/.env.local': 'BACKEND_URL=https://never-contact.invalid\nNEXT_PUBLIC_BUSINESS_PROFILE=salon\n',
    'backend/data/keep.txt': 'Existing synthetic development data must stay untouched.\n',
}
GENERATED = {'.venv', 'node_modules', '__pycache__', '.next', 'dist', '.ruff_cache'}


def inventory(source: Path) -> dict[str, str]:
    result = {}
    for directory, names, files in os.walk(source):
        names[:] = [name for name in names if name not in GENERATED]
        for name in files:
            path = Path(directory) / name
            if not path.is_symlink():
                result[str(path.relative_to(source))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def digest(files: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


def closed_ports(ports: list[int]) -> bool:
    for port in ports:
        with socket.socket() as probe:
            probe.settimeout(1)
            if probe.connect_ex(('127.0.0.1', port)) == 0:
                return False
    return True


def captured_output(text: str) -> str:
    text = re.sub(r'\x1b\[[0-9;?]*[A-Za-z]', '', text)
    text = re.sub(r'/(?:Users|home)/[a-zA-Z0-9_.-]+/[^\s\n]*', 'SOURCE_PATH', text)
    text = re.sub(r'/(?:private/)?var/folders/[^\s\n]*', 'TEMP_DIRECTORY', text)
    return '\n'.join(line.rstrip() for line in text.splitlines()).rstrip() + '\n'


def verify(ref: str, ports: list[int], report_path: Path) -> int:
    commit = subprocess.check_output(['git', 'rev-parse', '--verify', '--end-of-options', ref + '^{commit}'],
                                     cwd=ROOT, text=True).strip()
    archive = subprocess.check_output(['git', 'archive', '--format=tar', commit], cwd=ROOT)
    (ROOT / 'dist').mkdir(exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='contributor-source-', dir=ROOT / 'dist') as directory:
        source = Path(directory) / 'source'
        source.mkdir()
        with tarfile.open(fileobj=io.BytesIO(archive)) as bundle:
            bundle.extractall(source, filter='data')
        for filename, contents in FIXTURES.items():
            target = source / filename
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open('x') as output:
                output.write(contents)
        before = inventory(source)
        env = dict(os.environ)
        cache = Path(env.get('UV_CACHE_DIR') or Path(directory) / 'uv-cache')
        cache_existed = cache.exists()
        env.update(OPENAI_API_KEY='synthetic-ignore-this', DATABASE_URL='postgresql://never-contact.invalid/app',
                   EHR_BACKEND='fhir', FHIR_BASE_URL='https://never-contact.invalid',
                   BACKEND_URL='https://never-contact.invalid', NEXT_PUBLIC_BUSINESS_PROFILE='salon',
                   NODE_ENV='production', INTEGRATION_PLUGIN_MODULES='["never_import_this_module"]',
                   UV_CACHE_DIR=str(cache))
        command = [sys.executable, 'scripts/dev.py', '--smoke', '--frontend-port', str(ports[0]),
                   '--backend-port', str(ports[1])]
        log = Path(directory) / 'command-output.txt'
        with log.open('w') as output:
            process = subprocess.Popen(command, cwd=source, env=env, stdout=output, stderr=subprocess.STDOUT)
            timed_out = False
            try:
                process.wait(timeout=420)
            except subprocess.TimeoutExpired:
                timed_out = True
            finally:
                with handling_signals(signal.SIG_IGN):
                    if process.poll() is None:
                        process.send_signal(signal.SIGTERM)
                        try:
                            process.wait(timeout=15)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait()
        raw = log.read_text()
        report_path.with_suffix('.txt').write_text(captured_output(
            raw.replace(str(source), 'SOURCE_EXPORT').replace(directory, 'TEMP_DIRECTORY')))
        after = inventory(source)
        changed = sorted(path for path in before if before[path] != after.get(path))
        added = sorted(set(after) - set(before))
        journeys = [json.loads(line) for line in raw.splitlines()
                    if line.startswith('{"report": "developer-quickstart"')]
        removed = not list((source / 'dist').glob('quickstart-*'))
        ports_closed = closed_ports(ports)
        populated_cache = cache.is_dir() and any(cache.iterdir())
        passed = (not timed_out and process.returncode == 0 and not changed and not added and removed and ports_closed
                  and populated_cache and len(journeys) == 1 and journeys[0].get('result') == 'pass')
        report = {'report': 'quickstart-source-verification', 'source_commit': commit,
                  'result': 'pass' if passed else 'fail', 'platform': platform.system(), 'machine': platform.machine(),
                  'unprivileged_execution': os.geteuid() != 0, 'fresh_source_export': True,
                  'no_git_metadata_required': not (source / '.git').exists(),
                  'installed_locked_dependencies': process.returncode == 0,
                  'command': ' '.join(command[1:]), 'exit_status': process.returncode,
                  'timed_out': timed_out,
                  'source_tree_before_sha256': digest(before), 'source_tree_after_sha256': digest(after),
                  'source_files_checked': len(before), 'changed_source_paths': changed, 'added_source_paths': added,
                  'generated_directories_excluded': sorted(GENERATED),
                  'fixtures': [{'path': path, 'contents': contents, 'before_sha256': before[path],
                                'after_sha256': after.get(path)} for path, contents in FIXTURES.items()],
                  'owned_demo_directories_removed': removed, 'demo_ports_closed': ports_closed,
                  'installer_uv_cache_populated': populated_cache,
                  'installer_uv_cache_existed_before': cache_existed,
                  'caller_journey': journeys[0] if len(journeys) == 1 else None,
                  'independent_human_walkthroughs': 0}
        report_path.write_text(json.dumps(report, indent=2) + '\n')
        print(json.dumps(report, indent=2))
        return 0 if passed else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ref', default='HEAD', help='Committed source snapshot to export; uncommitted changes are not used.')
    parser.add_argument('--frontend-port', type=int, default=3311)
    parser.add_argument('--backend-port', type=int, default=8104)
    parser.add_argument('--report', type=Path, default=ROOT / 'dist/quickstart-verification.json',
                        help='Write JSON evidence and a sibling .txt command-output file.')
    args = parser.parse_args(argv)
    if sys.version_info < (3, 12) or os.name != 'posix':
        parser.error('Use Python 3.12+ on a POSIX system.')
    try:
        with handling_signals(interrupted):
            return verify(args.ref, [args.frontend_port, args.backend_port], args.report)
    except (KeyboardInterrupt, DemoInterrupted) as error:
        print('Source verification interrupted before completion.')
        return 128 + (error.signum if isinstance(error, DemoInterrupted) else signal.SIGINT)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print('Source verification could not complete: ' + type(error).__name__)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
