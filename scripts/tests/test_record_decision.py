import csv
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class DecisionLogTest(unittest.TestCase):
    def test_log_is_diffable_text_and_cells_cannot_create_formulas_or_extra_rows(self):
        script = Path(__file__).parents[1] / 'record_decision.py'
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / 'decisions.tsv'
            subprocess.run([sys.executable, str(script), str(log), 'test', '=formula',
                            'two\nlines', 'evidence', 'passed'], check=True)
            self.assertNotIn(b'\r', log.read_bytes())
            with log.open(newline='') as source:
                rows = list(csv.reader(source, delimiter='\t'))
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[1][2:4], ["'=formula", 'two lines'])
