#!/usr/bin/env python3
"""Start a keyless caller demo with disposable records and owned process cleanup."""
from __future__ import annotations

import argparse
import errno
import json
import os
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from http.client import HTTPException
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / 'backend'
FRONTEND = ROOT / 'frontend'
HTTP = build_opener(ProxyHandler({}))
BACKEND_CODE = '''
import os, sys
from pathlib import Path
from app.pilot.isolation import child_environment, check
os.environ.update(child_environment(Path.cwd()))
os.environ.update(AGENT_MODEL='demo', SUPERVISOR_MODEL='demo', SCHEDULING_MODEL='demo', TRIAGE_MODEL='demo')
from app.agent.registry import BY_ID
os.environ['AGENT_ROLE_MODELS'] = __import__('json').dumps({role: 'demo' for role in BY_ID})
from app.core.config import settings
problems = check(settings, Path.cwd())
if problems:
    raise SystemExit('Demo isolation refused: ' + '; '.join(problems))
from contextlib import closing
from app.db.database import connect, init_db
init_db()
# Only this new synthetic database is touched. Keep the documented first booking repeatable.
with closing(connect()) as conn, conn:
    conn.execute("UPDATE appointments SET status='cancelled' WHERE patient_id='PAT-1001'")
import uvicorn
uvicorn.run('app.main:app', host='127.0.0.1', port=int(sys.argv[1]), workers=1,
            access_log=False, log_level='warning')
'''


class DemoError(Exception):
    pass


class DemoInterrupted(Exception):
    def __init__(self, signum):
        self.signum = signum


def tool_environment() -> dict[str, str]:
    # No provider, database, connector, proxy or public browser settings are inherited.
    names = ('PATH', 'HOME', 'LANG', 'LC_ALL', 'LC_CTYPE', 'TMPDIR', 'SYSTEMROOT')
    return {name: os.environ[name] for name in names if name in os.environ}


def install_environment() -> dict[str, str]:
    # Dependency tools need cache, proxy, registry and certificate settings. These
    # never enter either application server's environment.
    names = {'UV_CACHE_DIR', 'UV_PYTHON_INSTALL_DIR', 'UV_NATIVE_TLS', 'UV_SYSTEM_CERTS',
             'UV_INDEX_URL', 'UV_EXTRA_INDEX_URL', 'UV_DEFAULT_INDEX', 'UV_INDEX',
             'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY', 'http_proxy', 'https_proxy',
             'all_proxy', 'no_proxy', 'SSL_CERT_FILE', 'SSL_CERT_DIR', 'NODE_EXTRA_CA_CERTS',
             'XDG_CACHE_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME'}
    return {**tool_environment(), **{name: value for name, value in os.environ.items()
            if name in names or name.lower().startswith('npm_config_') or name.startswith('UV_INDEX_')}}


def prerequisites(frontend_port: int, backend_port: int) -> None:
    if sys.version_info < (3, 12):
        raise DemoError('Python 3.12 or newer is required. Run this script with your installed Python 3.12+ interpreter.')
    if os.name != 'posix':
        raise DemoError('This launcher needs POSIX process groups. See docs/quickstart.md for verified platforms and manual setup.')
    if frontend_port == backend_port:
        raise DemoError('Choose different frontend and backend ports.')
    for name in ('uv', 'node', 'npm'):
        if not shutil.which(name):
            raise DemoError(f'Install {name} first. See docs/quickstart.md.')
    version = subprocess.check_output(['node', '--version'], text=True, env=tool_environment()).strip()
    match = re.fullmatch(r'v(\d+)\.(\d+)\.(\d+)', version)
    if not match or tuple(map(int, match.groups())) < (22, 18, 0):
        raise DemoError('Node.js 22.18 or newer is required.')
    for port in (frontend_port, backend_port):
        # On macOS a reusable specific bind can coexist with a wildcard listener.
        # A live listener must be refused before permitting recently closed sockets.
        with socket.socket() as connection:
            connection.settimeout(.2)
            if connection.connect_ex(('127.0.0.1', port)) != errno.ECONNREFUSED:
                raise DemoError(f'Port {port} is in use. Choose --frontend-port and --backend-port, or stop its owner.')
        with socket.socket() as probe:
            try:
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                probe.bind(('127.0.0.1', port))
                probe.listen()
            except OSError:
                raise DemoError(f'Port {port} is in use. Choose --frontend-port and --backend-port, or stop its owner.') from None


def copy_frontend(target: Path) -> None:
    target.mkdir()
    for name in ('package.json', 'package-lock.json', 'next.config.ts', 'tsconfig.json',
                 'postcss.config.mjs', 'eslint.config.mjs', 'AGENTS.md'):
        source = FRONTEND / name
        if source.is_file() and not source.is_symlink():
            shutil.copy2(source, target / name)
    for name in ('src', 'public'):
        source = FRONTEND / name
        if source.is_dir():
            def ignored(directory, names):
                return [n for n in names if n.startswith('.env') or (Path(directory) / n).is_symlink()]
            shutil.copytree(source, target / name, ignore=ignored)
    (target / 'node_modules').symlink_to(FRONTEND / 'node_modules', target_is_directory=True)


def request(url: str, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = Request(url, data=data, headers={'Content-Type': 'application/json'})
    with HTTP.open(req, timeout=10) as response:
        return json.load(response) if response.headers.get_content_type() == 'application/json' else response.read()


def wait_ready(url: str, processes: list[subprocess.Popen], timeout: float, *, backend: bool = False) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if any(process.poll() is not None for process in processes):
            raise DemoError('A demo server stopped during startup. Review its output above.')
        try:
            value = request(url)
            if backend and (not isinstance(value, dict) or value.get('demo_mode') is not True):
                raise DemoError('The backend did not confirm scripted demo mode.')
            return
        except (URLError, TimeoutError, HTTPException, ConnectionError):
            time.sleep(.2)
    raise DemoError('Demo startup timed out. Stop it and review docs/quickstart.md.')


def stop(processes: list[subprocess.Popen]) -> None:
    for process in processes:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    deadline = time.monotonic() + 5
    for process in processes:
        try:
            process.wait(timeout=max(.1, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            pass
        # npm can exit before its children. Terminate any remaining owned group too.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()


@contextmanager
def handling_signals(handler):
    previous = {number: signal.getsignal(number) for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    try:
        for number in previous:
            signal.signal(number, handler)
        yield
    finally:
        for number, old in previous.items():
            signal.signal(number, old)


@contextmanager
def runtime_directory():
    scratch = tempfile.TemporaryDirectory(prefix='quickstart-', dir=ROOT / 'dist')
    processes = []
    try:
        yield Path(scratch.name), processes
    finally:
        # A second interrupt must not skip process cleanup or removal of the owned files.
        with handling_signals(signal.SIG_IGN):
            try:
                stop(processes)
            finally:
                scratch.cleanup()


def install(command: list[str], cwd: Path) -> None:
    process = subprocess.Popen(command, cwd=cwd, env=install_environment(), start_new_session=True)
    try:
        status = process.wait()
        if status:
            raise subprocess.CalledProcessError(status, command)
    finally:
        with handling_signals(signal.SIG_IGN):
            stop([process])


def smoke(base: str, work: Path) -> None:
    def appointments():
        with sqlite3.connect(work / 'pilot.db') as conn:
            return dict(conn.execute('SELECT app_id,status FROM appointments'))
    before = appointments()
    session = request(base + '/api/chat/sessions', {})
    if 'demo' not in session['reply'].lower():
        raise DemoError('The demo greeting is missing.')
    endpoint = base + '/api/chat/sessions/' + session['session_id'] + '/messages'
    for message in ('Find an appointment with Doctor Okafor.', 'The first one',
                    "I'm Maria Gonzalez, born March 14, 1978."):
        request(endpoint, {'message': message})
    if appointments() != before:
        raise DemoError('An appointment changed before confirmation.')
    request(endpoint, {'message': 'Yes'})
    after = appointments()
    created = set(after) - set(before)
    if len(created) != 1 or after[next(iter(created))] != 'scheduled':
        raise DemoError('The scripted booking did not produce one verified appointment.')
    appointment = next(iter(created))
    request(endpoint, {'message': 'Cancel appointment ' + appointment})
    if appointments()[appointment] != 'scheduled':
        raise DemoError('The appointment was cancelled before confirmation.')
    request(endpoint, {'message': 'Yes'})
    if appointments()[appointment] != 'cancelled':
        raise DemoError('The scripted cancellation was not verified.')
    print(json.dumps({'report': 'developer-quickstart', 'synthetic_only': True, 'result': 'pass',
                      'gates': ['scripted_greeting', 'frontend_proxy', 'booking_after_confirmation',
                                'cancellation_after_confirmation']}), flush=True)


def interrupted(signum, _frame):
    raise DemoInterrupted(signum)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--frontend-port', type=int, default=3000)
    parser.add_argument('--backend-port', type=int, default=8000)
    parser.add_argument('--check', action='store_true', help='Check prerequisites and ports without installing or starting.')
    parser.add_argument('--no-install', action='store_true', help='Use existing locked dependency installations.')
    parser.add_argument('--smoke', action='store_true', help='Verify a scripted booking/cancellation and exit.')
    parser.add_argument('--timeout', type=float, default=120, help='Startup timeout per server, in seconds.')
    args = parser.parse_args(argv)
    if not all(1024 <= port <= 65535 for port in (args.frontend_port, args.backend_port)) or not 0 < args.timeout <= 600:
        parser.error('Use ports 1024–65535 and a timeout greater than 0 and at most 600 seconds.')
    try:
        prerequisites(args.frontend_port, args.backend_port)
        if args.check:
            print('Prerequisites and requested loopback ports are available. No files changed.')
            return 0
        env = tool_environment()
        if not args.no_install:
            with handling_signals(interrupted):
                install(['uv', 'sync', '--locked'], BACKEND)
                install(['npm', 'ci'], FRONTEND)
        python = BACKEND / '.venv/bin/python'
        if not python.is_file() or not (FRONTEND / 'node_modules/.bin/next').is_file():
            raise DemoError('Dependencies are missing. Run without --no-install.')
        (ROOT / 'dist').mkdir(exist_ok=True)
        with handling_signals(interrupted), runtime_directory() as (scratch, processes):
            work, frontend = scratch / 'work', scratch / 'frontend'
            work.mkdir()
            copy_frontend(frontend)
            processes.append(subprocess.Popen([str(python), '-c', BACKEND_CODE, str(args.backend_port)],
                cwd=work, env={**env, 'PYTHONPATH': str(BACKEND), 'PYTHONDONTWRITEBYTECODE': '1'}, start_new_session=True))
            backend_url = f'http://127.0.0.1:{args.backend_port}'
            base = f'http://127.0.0.1:{args.frontend_port}'
            wait_ready(backend_url + '/ready', processes, args.timeout, backend=True)
            frontend_env = {**env, 'BACKEND_URL': backend_url, 'NEXT_PUBLIC_BUSINESS_PROFILE': 'clinic',
                'LIVEKIT_PUBLIC_URL': 'ws://127.0.0.1:7880', 'TRUST_PROXY_HEADERS': 'false',
                'OFD_DEMO_DEPENDENCIES': str(FRONTEND), 'NEXT_TELEMETRY_DISABLED': '1'}
            processes.append(subprocess.Popen(['npm', 'run', 'dev', '--', '--hostname', '127.0.0.1',
                '--port', str(args.frontend_port)], cwd=frontend, env=frontend_env, start_new_session=True))
            wait_ready(base, processes, args.timeout)
            print(f'\nScripted demo: {base}\nNo model keys or voice services used. Ctrl+C stops this demo and removes its records.', flush=True)
            if args.smoke:
                smoke(base, work)
            else:
                while all(process.poll() is None for process in processes):
                    time.sleep(.5)
                raise DemoError('A demo server stopped. Both owned servers have been shut down.')
        return 0
    except (KeyboardInterrupt, DemoInterrupted) as error:
        print('\nDemo interrupted before completion.' if args.smoke else '\nDemo stopped by signal.', flush=True)
        return 128 + (error.signum if isinstance(error, DemoInterrupted) else signal.SIGINT)
    except (DemoError, subprocess.CalledProcessError, OSError) as error:
        message = str(error) if isinstance(error, DemoError) else type(error).__name__ + '. Review the command output above.'
        print('Demo could not complete: ' + message, file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
