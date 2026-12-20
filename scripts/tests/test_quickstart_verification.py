import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).parents[1]
with patch.object(sys, 'path', [str(SCRIPTS), *sys.path]):
    spec = importlib.util.spec_from_file_location('quickstart_verifier', SCRIPTS / 'verify_quickstart.py')
    verifier = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(verifier)


class SourceVerificationTest(unittest.TestCase):
    def test_inventory_detects_source_and_fixture_changes_without_hashing_installed_trees(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory)
            (source / 'guide.md').write_text('# Guide\n')
            (source / '.env').write_text('synthetic fixture')
            (source / 'node_modules').mkdir()
            (source / 'node_modules/generated.js').write_text('generated dependency')
            before = verifier.inventory(source)
            self.assertEqual(set(before), {'.env', 'guide.md'})
            (source / 'node_modules/generated.js').write_text('different dependency')
            self.assertEqual(verifier.inventory(source), before)
            (source / '.env').write_text('changed fixture')
            self.assertNotEqual(verifier.inventory(source)['.env'], before['.env'])
            self.assertNotEqual(verifier.digest(verifier.inventory(source)), verifier.digest(before))

    def test_captured_output_removes_private_paths_and_terminal_controls(self):
        private_path = '/home/' + 'synthetic-user/project/data'
        output = verifier.captured_output('\x1b[31m' + private_path + '\x1b[0m   \n\n')
        self.assertEqual(output, 'SOURCE_PATH\n')
