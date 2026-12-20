#!/usr/bin/env python3
"""Run the synthetic rehearsal against the built Linux backend, with no provider egress."""
import argparse
import json
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

LAUNCHER = Path(__file__).resolve().with_name('rehearse_pilot.py')
RUN = '''
import importlib.util
from pathlib import Path
spec = importlib.util.spec_from_file_location('pilot_launcher', '/work/scripts/rehearse_pilot.py')
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)
launcher.BACKEND = Path('/app')  # installed image layout, instead of the source checkout layout
raise SystemExit(launcher.main())
'''


def _failure_report(stdout: str, stderr: str, show_stderr: bool) -> None:
    try:
        report = json.loads(stdout)
    except ValueError:
        report = None
    if isinstance(report, dict) and report.get('report') in {'pilot-rehearsal', 'owner-release-rehearsal'} and report.get('synthetic_only') is True:
        print(json.dumps(report, indent=2))
    else:
        print('No rehearsal report received. Use --show-container-stderr for startup diagnostics.')
    if show_stderr and stderr:
        print(stderr, file=sys.stderr)


def _remove_owned(name: str, env=None) -> bool:
    try:
        result = subprocess.run(['docker', 'rm', '-f', '-v', name], check=False,
                                capture_output=True, text=True, timeout=30, env=env)
    except (OSError, subprocess.TimeoutExpired):
        print('Could not complete cleanup of owned container ' + name)
        return False
    if result.returncode and 'No such container' not in result.stderr:
        print('Could not complete cleanup of owned container ' + name)
        return False
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image', default='voice-agent-release-backend')
    parser.add_argument('--suite', choices=('pilot', 'owner'), default='pilot')
    parser.add_argument('--report', type=Path, help='Save the complete validated synthetic report as JSON.')
    parser.add_argument('--platform', default='linux/amd64', help='Platform of the currently supported backend image')
    parser.add_argument('--timeout', type=float, default=360, help='Maximum container runtime in seconds')
    parser.add_argument('--show-container-stderr', action='store_true', help='Print unredacted startup/debug stderr')
    args = parser.parse_args(argv)
    if not 0 < args.timeout <= 3600:
        parser.error('--timeout must be greater than 0 and at most 3600 seconds')
    name = 'pilot-container-check-' + uuid4().hex[:12]
    # Mount only the launcher. Application code and dependencies must come from the image.
    code = 1
    try:
        result = subprocess.run(['docker', 'run', '--rm', '--name', name, '--platform', args.platform,
            '--network', 'none', '--read-only', '--tmpfs', '/tmp:mode=1777', '--mount',
            f'type=bind,src={LAUNCHER},dst=/work/scripts/rehearse_pilot.py,readonly',
            '--entrypoint', 'python', args.image, '-c', RUN, '--suite', args.suite], check=False,
            capture_output=True, text=True, timeout=args.timeout)
        code = _evaluate(result, args.show_container_stderr, suite=args.suite, report_path=args.report)
    except subprocess.TimeoutExpired:
        print('Container rehearsal timed out; removing owned container ' + name)
    except OSError:
        print('Docker could not be started for the container rehearsal.')
    finally:
        if not _remove_owned(name):
            code = 1
    return code


def _evaluate(result: subprocess.CompletedProcess, show_stderr: bool, *, suite: str = 'pilot',
              report_path: Path | None = None) -> int:
    expected_gates = 7 if suite == 'owner' else 11
    if result.returncode:
        print(f'Container rehearsal failed (exit {result.returncode}).')
        _failure_report(result.stdout, result.stderr, show_stderr)
        return 1
    try:
        report = json.loads(result.stdout)
        passed = (report['result'] == 'pass' and report['synthetic_only'] is True and
                  len(report['gates']) == expected_gates and all(g['status'] == 'passed' for g in report['gates']) and
                  report['launcher']['dedicated_process'] is True and
                  report['launcher']['inherited_environment'] is False and
                  report['launcher']['work_directory_removed'] is True)
    except (ValueError, KeyError, TypeError):
        passed = False
    if not passed:
        print('Container rehearsal returned incomplete or failed evidence.')
        _failure_report(result.stdout, result.stderr, show_stderr)
        return 1
    if report_path is not None:
        try:
            report_path.write_text(json.dumps(report, indent=2) + '\n')
        except OSError:
            print('Could not save the validated container rehearsal report.')
            return 1
    print(f'Linux backend {suite} rehearsal passed all {expected_gates} gates; no network, inherited credentials or retained database.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
