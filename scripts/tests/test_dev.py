"""The keyless launcher must preserve local settings and clean up only owned children."""
import importlib.util
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('dev', Path(__file__).parents[1] / 'dev.py')
dev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dev)


class DeveloperDemoTest(unittest.TestCase):
    def test_environment_does_not_pass_provider_database_or_proxy_credentials(self):
        values = {'OPENAI_API_KEY': 'private-test-only', 'DATABASE_URL': 'private-test-only',
                  'HTTP_PROXY': 'private-test-only', 'NEXT_PUBLIC_BUSINESS_PROFILE': 'private-test-only',
                  'PATH': os.defpath, 'HOME': '/tmp'}
        with patch.dict(os.environ, values, clear=True):
            self.assertEqual(dev.tool_environment(), {'PATH': os.defpath, 'HOME': '/tmp'})

    def test_dependency_tools_keep_cache_and_network_configuration_out_of_server_env(self):
        values = {'UV_CACHE_DIR': '/tmp/synthetic-cache', 'HTTPS_PROXY': 'https://proxy.example.test',
                  'UV_PYTHON_INSTALL_DIR': '/tmp/synthetic-python', 'UV_NATIVE_TLS': 'true',
                  'XDG_CONFIG_HOME': '/tmp/synthetic-config',
                  'SSL_CERT_FILE': '/tmp/synthetic-ca.pem', 'NODE_EXTRA_CA_CERTS': '/tmp/synthetic-ca.pem',
                  'npm_config_registry': 'https://registry.example.test', 'OPENAI_API_KEY': 'private-test-only'}
        with patch.dict(os.environ, values, clear=True):
            install = dev.install_environment()
            for name, value in values.items():
                if name == 'OPENAI_API_KEY':
                    self.assertNotIn(name, install)
                else:
                    self.assertEqual(install[name], value)
                self.assertNotIn(name, dev.tool_environment())

    def test_old_python_has_an_actionable_prerequisite_error(self):
        with (patch.object(dev.sys, 'version_info', (3, 9, 6)),
              self.assertRaisesRegex(dev.DemoError, 'Python 3.12')):
            dev.prerequisites(3100, 8100)

    def test_frontend_copy_excludes_env_cache_local_files_and_symlinks(self):
        with tempfile.TemporaryDirectory() as directory:
            source, target = Path(directory) / 'source', Path(directory) / 'copy'
            (source / 'src').mkdir(parents=True)
            (source / 'src/app.ts').write_text('public source')
            (source / 'src/.env.local').write_text('private-source-env')
            (source / '.env.local').write_text('private-root-env')
            (source / 'private.txt').write_text('private-local-file')
            (source / 'src/linked.txt').symlink_to(source / 'private.txt')
            (source / '.next').mkdir()
            (source / 'package.json').write_text('{}')
            with patch.object(dev, 'FRONTEND', source):
                dev.copy_frontend(target)
            self.assertEqual((target / 'src/app.ts').read_text(), 'public source')
            self.assertFalse((target / '.env.local').exists())
            self.assertFalse((target / 'src/.env.local').exists())
            self.assertFalse((target / 'private.txt').exists())
            self.assertFalse((target / 'src/linked.txt').exists())
            self.assertFalse((target / '.next').exists())
            self.assertEqual((source / '.env.local').read_text(), 'private-root-env')

    def test_occupied_port_is_refused_without_stopping_its_owner(self):
        with socket.socket() as owner:
            owner.bind(('127.0.0.1', 0))
            owner.listen()
            port = owner.getsockname()[1]
            with (patch.object(dev.shutil, 'which', return_value='/synthetic/tool'),
                  patch.object(dev.subprocess, 'check_output', return_value='v22.18.0'),
                  self.assertRaisesRegex(dev.DemoError, 'in use')):
                dev.prerequisites(port, port + 1 if port < 65535 else port - 1)
            self.assertEqual(owner.getsockname()[1], port)

    def test_wildcard_and_reusable_listeners_are_still_refused(self):
        for host in ('127.0.0.1', '0.0.0.0'):
            for option in (None, socket.SO_REUSEADDR, getattr(socket, 'SO_REUSEPORT', None)):
                with self.subTest(host=host, option=option), socket.socket() as owner:
                    if option is not None:
                        owner.setsockopt(socket.SOL_SOCKET, option, 1)
                    owner.bind((host, 0))
                    owner.listen()
                    port = owner.getsockname()[1]
                    with (patch.object(dev.shutil, 'which', return_value='/synthetic/tool'),
                          patch.object(dev.subprocess, 'check_output', return_value='v22.18.0'),
                          self.assertRaisesRegex(dev.DemoError, 'in use')):
                        dev.prerequisites(port, port + 1 if port < 65535 else port - 1)

    @unittest.skipUnless(os.name == 'posix', 'Owned process groups require POSIX')
    def test_cleanup_stops_owned_group_and_preserves_unrelated_process(self):
        unrelated = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], start_new_session=True)
        owned = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], start_new_session=True)
        try:
            dev.stop([owned])
            self.assertIsNotNone(owned.poll())
            self.assertIsNone(unrelated.poll())
        finally:
            if unrelated.poll() is None:
                os.killpg(unrelated.pid, signal.SIGTERM)
            unrelated.wait(timeout=5)
            if owned.poll() is None:
                os.killpg(owned.pid, signal.SIGKILL)
                owned.wait(timeout=5)

    @unittest.skipUnless(os.name == 'posix', 'Owned process groups require POSIX')
    def test_cleanup_removes_a_child_that_outlives_the_group_leader(self):
        child = ("import signal,socket,sys,time; from pathlib import Path; "
                 "signal.signal(signal.SIGTERM,signal.SIG_IGN); s=socket.socket(); "
                 "s.bind(('127.0.0.1',0)); s.listen(); "
                 "Path(sys.argv[1]).write_text(str(s.getsockname()[1])); time.sleep(60)")
        parent = 'import subprocess,sys,time; subprocess.Popen([sys.executable,"-c",sys.argv[1],sys.argv[2]]); time.sleep(60)'
        with tempfile.TemporaryDirectory() as directory:
            ready = Path(directory) / 'port'
            owned = subprocess.Popen([sys.executable, '-c', parent, child, str(ready)], start_new_session=True)
            try:
                deadline = time.monotonic() + 5
                while not ready.exists() and time.monotonic() < deadline:
                    time.sleep(.02)
                self.assertTrue(ready.exists())
                port = int(ready.read_text())
                dev.stop([owned])
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    with socket.socket() as probe:
                        probe.settimeout(.1)
                        if probe.connect_ex(('127.0.0.1', port)) != 0:
                            break
                    time.sleep(.02)
                else:
                    self.fail('The child kept its listener after the demo stopped.')
            finally:
                dev.stop([owned])


if __name__ == '__main__':
    unittest.main()
