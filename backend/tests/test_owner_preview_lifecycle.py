"""The browser fixture must remove its private access and records after real SIGTERM."""
import json
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen


def test_disposable_preview_server_cleans_up_on_termination(tmp_path):
    root = Path(__file__).resolve().parents[2]
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    access_file = tmp_path / 'private-access.json'
    process = subprocess.Popen([sys.executable, str(root / 'scripts/serve_owner_preview.py'), '--port', str(port),
                                '--credentials-file', str(access_file)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            assert process.poll() is None, 'The disposable server exited before readiness'
            try:
                with urlopen(f'http://127.0.0.1:{port}/health', timeout=1) as response:
                    if response.status == 200:
                        break
            except (URLError, TimeoutError, ConnectionError):
                time.sleep(0.05)
        else:
            raise AssertionError('The disposable server did not become ready')
        private = json.loads(access_file.read_text())
        directory = Path(private['data_directory'])
        assert private['synthetic_only'] is True and directory.is_dir()
        process.terminate()
        process.communicate(timeout=15)
        assert not access_file.exists()
        assert not directory.exists()
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate(timeout=10)
