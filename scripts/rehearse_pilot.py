#!/usr/bin/env python3
"""Run the synthetic pilot rehearsal in a dedicated process on disposable data.

Usage (from backend/):  uv run python ../scripts/rehearse_pilot.py [--report FILE]

The rehearsal child starts with an empty environment inside a new empty temporary directory, so no
developer `.env`, DATABASE_URL, provider key or connector setting can reach it. It drives the real
booking, reminder and callback flows with scripted models and the sandbox connector, prints a redacted
JSON report, and the directory (with its SQLite database) is deleted afterwards. This launcher never
imports the application. Exit status: 0 passed, 1 a gate failed, 2 refused (isolation or setup),
3 rehearsal error or timeout. A pass is synthetic evidence only, never a real-patient launch gate.
"""
import argparse
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / 'backend'
REQUIRED_MODULES = ('fastapi', 'pydantic_settings', 'httpx')


def _emit(report: dict, path: Path | None) -> None:
    text = json.dumps(report, indent=2)
    print(text)
    if path:
        path.write_text(text + '\n')


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--suite', choices=('pilot', 'owner'), default='pilot', help='Synthetic journey to verify.')
    parser.add_argument('--report', type=Path, help='Also write the JSON report to this file.')
    parser.add_argument('--work-root', type=Path, help='Existing directory for the temporary work directory '
                        '(default: the system temp directory). A new empty subdirectory is always used.')
    parser.add_argument('--timeout', type=float, default=300, help='Seconds before the child is stopped.')
    parser.add_argument('--show-child-stderr', action='store_true', help='Print the child stderr for debugging. '
                        'It holds synthetic data only, but it is not redacted.')
    args = parser.parse_args(argv)
    report_name = 'owner-release-rehearsal' if args.suite == 'owner' else 'pilot-rehearsal'
    if missing := [name for name in REQUIRED_MODULES if importlib.util.find_spec(name) is None]:
        print('Missing backend dependencies (' + ', '.join(missing) + '). Run from backend/: '
              'uv run python ../scripts/rehearse_pilot.py', file=sys.stderr)
        return 2
    if args.work_root is not None and not args.work_root.is_dir():
        print('--work-root must be an existing directory.', file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix='pilot-rehearsal-', dir=args.work_root) as directory:
        scratch = Path(directory).resolve()
        workdir, homedir = scratch / 'work', scratch / 'home'
        workdir.mkdir()
        homedir.mkdir()
        # Built from nothing: no inherited secrets, database URLs, proxies or Python path tweaks.
        env = {'PATH': os.defpath, 'HOME': str(homedir), 'PYTHONPATH': str(BACKEND), 'PYTHONNOUSERSITE': '1',
               'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONUTF8': '1', 'TZ': 'UTC',
               'PILOT_REHEARSAL_WORKDIR': str(workdir)}
        try:
            module = 'app.owner_rehearsal' if args.suite == 'owner' else 'app.pilot'
            child = subprocess.run([sys.executable, '-m', module], cwd=workdir, env=env,
                                   capture_output=True, text=True, timeout=args.timeout)
        except subprocess.TimeoutExpired:
            _emit({'report': report_name, 'result': 'error', 'synthetic_only': True,
                   'error': f'Rehearsal exceeded {args.timeout:g} seconds and was stopped.'}, args.report)
            return 3
    if args.show_child_stderr and child.stderr:
        print(child.stderr, file=sys.stderr)
    try:
        report = json.loads(child.stdout)
    except ValueError:
        _emit({'report': report_name, 'result': 'error', 'synthetic_only': True,
               'error': 'The rehearsal process ended without a report (exit ' + str(child.returncode) + '). '
                        'Rerun with --show-child-stderr to debug.'}, args.report)
        return 3
    report['launcher'] = {'dedicated_process': True, 'inherited_environment': False,
                          'work_directory_removed': not workdir.exists(), 'exit_status': child.returncode}
    _emit(report, args.report)
    if workdir.exists():
        return 3
    return child.returncode if child.returncode in (0, 1, 2) else 3


if __name__ == '__main__':
    sys.exit(main())
