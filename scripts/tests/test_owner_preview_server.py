"""The optional local preview must not clobber access files or bind privileged ports."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / 'serve_owner_preview.py'


class OwnerPreviewServerTest(unittest.TestCase):
    def test_existing_private_file_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'access.json'
            target.write_text('existing-private-content')
            result = subprocess.run([sys.executable, str(SCRIPT), '--credentials-file', str(target)],
                                    capture_output=True, text=True, timeout=10, check=False)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(target.read_text(), 'existing-private-content')
            self.assertNotIn('existing-private-content', result.stdout + result.stderr)

    def test_privileged_port_is_refused_before_startup(self):
        result = subprocess.run([sys.executable, str(SCRIPT), '--port', '80'],
                                capture_output=True, text=True, timeout=10, check=False)
        self.assertEqual(result.returncode, 2)


if __name__ == '__main__':
    unittest.main()
