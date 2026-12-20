"""Drive real dev.main with stub executables and actual loopback readiness responses."""
import importlib.util
import json
import os
import shlex
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / 'dev.py'
spec = importlib.util.spec_from_file_location('dev_lifecycle', SCRIPT)
dev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dev)

STUB = '''
import json,os,signal,subprocess,sys,time
from pathlib import Path
from http.server import BaseHTTPRequestHandler,HTTPServer
role,root=sys.argv[1],Path(sys.argv[2])
config=json.loads((root/'control.json').read_text())
if role=='installer':
    subprocess.Popen([sys.executable,__file__,'install-child',str(root),'0'])
    (root/'installer.ready').write_text(json.dumps({'pid':os.getpid(),'port':0}))
    time.sleep(60)
    raise SystemExit(0)
if role=='backend' and config.get('startup_failure'):
    raise SystemExit(2)
if role=='backend' and config.get('ignore_term'):
    signal.signal(signal.SIGTERM,lambda *_: (root/'term-seen').write_text('yes'))
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header('Content-Type','application/json')
        self.end_headers()
        self.wfile.write(b'{"demo_mode":true}')
    def log_message(self,*args): pass
server=HTTPServer(('127.0.0.1',int(sys.argv[-1])),Handler)
(root/(role+'.ready')).write_text(json.dumps({'pid':os.getpid(),'port':server.server_port}))
server.serve_forever()
'''


def launcher(root: Path, ports: list[str], smoke: bool, installing: bool):
    dev.ROOT, dev.BACKEND, dev.FRONTEND = root, root / 'backend', root / 'frontend'
    if smoke:
        def blocked_smoke(*_):
            (root / 'smoke-entered').write_text('yes')
            time.sleep(60)
        dev.smoke = blocked_smoke
    args = ['--frontend-port', ports[0], '--backend-port', ports[1], '--timeout', '5']
    if not installing:
        args.append('--no-install')
    raise SystemExit(dev.main(args + (['--smoke'] if smoke else [])))


@unittest.skipUnless(os.name == 'posix', 'Lifecycle checks require POSIX process groups')
class DemoMainLifecycleTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.ports = []
        while len(set(self.ports)) < 2:
            with socket.socket() as probe:
                probe.bind(('127.0.0.1', 0))
                self.ports.append(probe.getsockname()[1])
        self.ports = list(dict.fromkeys(self.ports))[:2]
        self.stub = self.root / 'stub.py'
        self.stub.write_text(STUB)
        self.tool(self.root / 'bin/node', "printf 'v22.18.0\\n'")
        self.tool(self.root / 'bin/uv', 'exit 0')
        for path, role in [(self.root / 'bin/npm', 'frontend'),
                           (self.root / 'backend/.venv/bin/python', 'backend')]:
            self.tool(path, 'exec ' + shlex.join([sys.executable, str(self.stub), role, str(self.root)]) + ' "$@"')
        self.tool(self.root / 'frontend/node_modules/.bin/next', 'exit 0')
        (self.root / 'frontend/src').mkdir()
        self.output = (self.root / 'output.txt').open('w')
        self.addCleanup(self.output.close)
        self.process = None
        self.addCleanup(self.clean_processes)

    def tool(self, path, body):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('#!/bin/sh\n' + body + '\n')
        path.chmod(0o755)

    def start(self, *, smoke=False, installing=False, **control):
        (self.root / 'control.json').write_text(json.dumps(control))
        if installing:
            self.tool(self.root / 'bin/uv', 'exec ' + shlex.join(
                [sys.executable, str(self.stub), 'installer', str(self.root)]) + ' "$@"')
        self.process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--launcher',
            str(self.root), *map(str, self.ports), str(int(smoke)), str(int(installing))],
            env={**dev.tool_environment(), 'PATH': str(self.root / 'bin') + os.pathsep + os.defpath},
            stdout=self.output, stderr=subprocess.STDOUT)

    def wait_for(self, name):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if (self.root / name).exists():
                return
            if self.process.poll() is not None:
                self.fail((self.root / 'output.txt').read_text())
            time.sleep(.02)
        self.fail('The synthetic launcher did not reach ' + name)

    def assert_clean(self):
        self.assertFalse(list((self.root / 'dist').glob('quickstart-*')))
        child_ports = [json.loads(path.read_text())['port'] for path in self.root.glob('*.ready')]
        for port in self.ports + child_ports:
            with socket.socket() as probe:
                probe.settimeout(.2)
                self.assertNotEqual(probe.connect_ex(('127.0.0.1', port)), 0)

    def clean_processes(self):
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        for path in self.root.glob('*.ready'):
            try:
                os.killpg(json.loads(path.read_text())['pid'], signal.SIGKILL)
            except ProcessLookupError:
                pass

    def test_main_cleans_after_terminal_close_sigterm_and_ctrl_c(self):
        for number in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
            with self.subTest(signal=number):
                for path in self.root.glob('*.ready'):
                    path.unlink()
                self.start()
                self.wait_for('frontend.ready')
                self.process.send_signal(number)
                self.assertEqual(self.process.wait(timeout=10), 128 + number)
                self.assert_clean()

    def test_second_ctrl_c_during_cleanup_cannot_leave_a_server(self):
        self.start(ignore_term=True)
        self.wait_for('frontend.ready')
        self.process.send_signal(signal.SIGINT)
        self.wait_for('term-seen')
        self.process.send_signal(signal.SIGINT)
        self.assertEqual(self.process.wait(timeout=10), 130)
        self.assert_clean()

    def test_interrupted_smoke_is_not_a_success(self):
        self.start(smoke=True)
        self.wait_for('smoke-entered')
        self.process.send_signal(signal.SIGINT)
        self.assertEqual(self.process.wait(timeout=10), 130)
        self.assertNotIn('"result": "pass"', (self.root / 'output.txt').read_text())
        self.assert_clean()

    def test_backend_startup_failure_cleans_its_runtime(self):
        self.start(startup_failure=True)
        self.assertEqual(self.process.wait(timeout=10), 1)
        self.assert_clean()

    def test_installer_and_its_child_stop_when_installation_is_interrupted(self):
        for number in (signal.SIGHUP, signal.SIGINT):
            with self.subTest(signal=number):
                for path in self.root.glob('*.ready'):
                    path.unlink()
                self.start(installing=True)
                self.wait_for('installer.ready')
                self.wait_for('install-child.ready')
                self.process.send_signal(number)
                self.assertEqual(self.process.wait(timeout=10), 128 + number)
                self.assert_clean()


class ReadinessRetryTest(unittest.TestCase):
    def test_a_dropped_connection_is_retried(self):
        class Handler(BaseHTTPRequestHandler):
            count = 0

            def do_GET(self):
                Handler.count += 1
                if Handler.count == 1:
                    self.close_connection = True
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'ready')

            def log_message(self, *_):
                pass
        server = HTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            dev.wait_ready(f'http://127.0.0.1:{server.server_port}', [], 3)
            self.assertGreaterEqual(Handler.count, 2)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


if __name__ == '__main__':
    if sys.argv[1:2] == ['--launcher']:
        launcher(Path(sys.argv[2]), sys.argv[3:5], sys.argv[5] == '1', sys.argv[6] == '1')
    else:
        unittest.main()
