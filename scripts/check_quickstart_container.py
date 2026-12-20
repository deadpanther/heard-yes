#!/usr/bin/env python3
"""Verify the committed quickstart on local Linux using a source-only read-only snapshot."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import signal
import subprocess
import tempfile
from pathlib import Path
from uuid import uuid4

from check_pilot_container import _remove_owned
from dev import DemoInterrupted, handling_signals, interrupted
from verify_quickstart import captured_output

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = ROOT / 'deploy/quickstart-verification.Dockerfile'
BOOTSTRAP = '''
import json,os,shutil,subprocess,sys
from pathlib import Path
project=Path('/workspace/project')
shutil.copytree('/snapshot',project)
tests=subprocess.run(['python','-m','unittest','discover','-s','scripts/tests','-q'],
    cwd=project,capture_output=True,text=True,check=False)
result=subprocess.run(['python','scripts/verify_quickstart.py','--report','/workspace/report.json'],
    cwd=project,capture_output=True,text=True,check=False)
path=Path('/workspace/report.json')
log=Path('/workspace/report.txt')
verification=json.loads(path.read_text()) if path.exists() else None
head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=project,text=True).strip()
tree=subprocess.check_output(['git','rev-parse','HEAD^{tree}'],cwd=project,text=True).strip()
print(json.dumps({'runner_exit_status':result.returncode,'source_commit':head,'source_tree':tree,
    'verification':verification,'command_output':log.read_text() if log.exists() else result.stdout+result.stderr,
    'script_tests_exit_status':tests.returncode,'script_tests_output':tests.stdout+tests.stderr,
    'tool_versions':{'python':sys.version.split()[0],
        **{tool:subprocess.check_output([tool,'--version'],text=True).strip() for tool in ['node','uv','git']}},
    'runner_unprivileged':os.geteuid()!=0}))
'''


def valid_result(payload: dict, commit: str, tree: str, platform: str) -> bool:
    report = payload.get('verification') or {}
    if not isinstance(report, dict):
        return False
    machines = {'linux/amd64': {'x86_64', 'amd64'}}
    return (payload.get('runner_exit_status') == 0 and payload.get('script_tests_exit_status') == 0
            and payload.get('runner_unprivileged') is True
            and payload.get('source_commit') == commit and payload.get('source_tree') == tree
            and report.get('source_commit') == commit and report.get('result') == 'pass'
            and report.get('platform') == 'Linux' and report.get('machine') in machines[platform]
            and report.get('unprivileged_execution') is True
            and report.get('source_tree_before_sha256') == report.get('source_tree_after_sha256')
            and bool(report.get('source_tree_before_sha256'))
            and report.get('changed_source_paths') == [] and report.get('added_source_paths') == []
            and all(report.get(name) is True for name in ('no_git_metadata_required',
                'installed_locked_dependencies', 'owned_demo_directories_removed',
                'demo_ports_closed', 'installer_uv_cache_populated')))


def local_docker_environment() -> dict[str, str]:
    # Docker's explicit context takes precedence over DOCKER_HOST. Pin the selected
    # Unix endpoint itself so a later default-context switch cannot redirect cleanup.
    context = subprocess.check_output(['docker', 'context', 'show'], text=True).strip()
    endpoint = (os.environ.get('DOCKER_HOST') if not os.environ.get('DOCKER_CONTEXT') else None)
    endpoint = endpoint or subprocess.check_output(
        ['docker', 'context', 'inspect', context, '--format', '{{.Endpoints.docker.Host}}'], text=True).strip()
    if not endpoint.startswith('unix://'):
        raise ValueError('Use a local Unix-socket Docker context for this check.')
    env = dict(os.environ)
    env.pop('DOCKER_CONTEXT', None)
    env.pop('BUILDX_BUILDER', None)
    env.pop('BUILDKIT_HOST', None)
    env['DOCKER_HOST'] = endpoint
    return env


def run_container(name: str, image: str, snapshot: Path, platform: str, timeout: float, docker_env=None):
    try:
        return subprocess.run(['docker', 'run', '--rm', '--name', name, '--platform', platform,
            '--mount', f'type=bind,src={snapshot},dst=/snapshot,readonly',
            '--entrypoint', 'python', image, '-c', BOOTSTRAP],
            capture_output=True, text=True, timeout=timeout, check=False, env=docker_env)
    finally:
        with handling_signals(signal.SIG_IGN):
            if not _remove_owned(name, env=docker_env):
                raise RuntimeError('The owned Linux-check container could not be confirmed removed.')


def verify(ref: str, platform: str, report_path: Path, timeout: float) -> int:
    # A failed or interrupted rerun must never look like the previous successful run.
    for output in (report_path, report_path.with_suffix('.txt'),
                   report_path.with_suffix('.tests.txt'), report_path.with_suffix('.build.txt')):
        output.unlink(missing_ok=True)
    docker_env = local_docker_environment()
    commit = subprocess.check_output(['git', 'rev-parse', '--verify', '--end-of-options', ref + '^{commit}'],
                                     cwd=ROOT, text=True).strip()
    tree = subprocess.check_output(['git', 'rev-parse', commit + '^{tree}'], cwd=ROOT, text=True).strip()
    (ROOT / 'dist').mkdir(exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='quickstart-linux-', dir=ROOT / 'dist') as directory:
        scratch = Path(directory)
        snapshot, build = scratch / 'snapshot', scratch / 'build'
        build.mkdir()
        shutil.copy2(DOCKERFILE, build / 'Dockerfile')
        subprocess.run(['git', 'init', '--quiet', '--template=', str(snapshot)], check=True)
        subprocess.run(['git', '-C', str(snapshot), 'fetch', '--quiet', '--depth=1', '--no-tags',
                        ROOT.as_uri(), commit], check=True)
        subprocess.run(['git', '-C', str(snapshot), '-c', 'core.hooksPath=/dev/null',
                        'checkout', '--quiet', '--detach', 'FETCH_HEAD'], check=True)
        (snapshot / '.git/FETCH_HEAD').unlink(missing_ok=True)
        # The private parent stays mode 0700; permit the container's distinct UID
        # to read only this owned source snapshot through its read-only mount.
        for path in [snapshot, *snapshot.rglob('*')]:
            if not path.is_symlink():
                path.chmod(0o755 if path.is_dir() or path.stat().st_mode & 0o111 else 0o644)
        iid = scratch / 'image-id'
        build_result = subprocess.run(['docker', 'build', '--builder', 'default', '--platform', platform, '--iidfile', str(iid),
                                       str(build)], capture_output=True, text=True, timeout=600,
                                       check=False, env=docker_env)
        report_path.with_suffix('.build.txt').write_text(captured_output(build_result.stdout + build_result.stderr))
        if build_result.returncode:
            print('Linux toolchain build failed. See the private sibling .build.txt report.')
            return 1
        image = iid.read_text().strip()
        name = 'ofd-quickstart-check-' + uuid4().hex[:12]
        result = run_container(name, image, snapshot, platform, timeout, docker_env)
        if result.returncode:
            report_path.with_suffix('.txt').write_text(captured_output(result.stdout + result.stderr))
            print('Linux verifier failed before producing accepted evidence. See the sibling .txt report.')
            return 1
        payload = json.loads(result.stdout)
        if not isinstance(payload, dict):
            raise TypeError('The Linux runner returned a non-object report.')
        output = payload.pop('command_output', '')
        report_path.with_suffix('.txt').write_text(captured_output(output))
        report_path.with_suffix('.tests.txt').write_text(captured_output(payload.pop('script_tests_output', '')))
        passed = valid_result(payload, commit, tree, platform)
        payload.update(report='linux-quickstart-container', result='pass' if passed else 'fail',
                       requested_platform=platform, image_id=image, local_docker_transport='unix',
                       dockerfile_sha256=hashlib.sha256(DOCKERFILE.read_bytes()).hexdigest(),
                       owned_container_removed=True, host_ports_published=False)
        report_path.write_text(json.dumps(payload, indent=2) + '\n')
        print(json.dumps(payload, indent=2))
        return 0 if passed else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ref', default='HEAD')
    parser.add_argument('--platform', choices=('linux/amd64',), default='linux/amd64',
                        help='Supported reference image platform; emulation may be used on ARM hosts.')
    parser.add_argument('--report', type=Path, default=ROOT / 'dist/linux-quickstart.json')
    parser.add_argument('--timeout', type=float, default=900)
    args = parser.parse_args(argv)
    if os.name != 'posix':
        parser.error('Use a POSIX host with a local Unix-socket Docker context.')
    if not 0 < args.timeout <= 1800:
        parser.error('--timeout must be greater than 0 and at most 1800 seconds.')
    try:
        with handling_signals(interrupted):
            return verify(args.ref, args.platform, args.report, args.timeout)
    except (KeyboardInterrupt, DemoInterrupted) as error:
        print('Linux verification interrupted; owned-container cleanup was attempted.')
        return 128 + (error.signum if isinstance(error, DemoInterrupted) else 2)
    except (OSError, ValueError, TypeError, RuntimeError, subprocess.SubprocessError) as error:
        print('Linux verification could not complete: ' + type(error).__name__)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
