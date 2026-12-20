"""The owner journey must remain reproducible without inherited settings or provider keys."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path


def test_isolated_owner_release_journey():
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run([sys.executable, str(root / 'scripts/rehearse_pilot.py'), '--suite', 'owner'],
                            capture_output=True, text=True, timeout=90,
                            env={**os.environ, 'DATABASE_URL': 'must-not-be-inherited', 'OPENAI_API_KEY': 'synthetic-must-not-be-inherited'})
    report = json.loads(result.stdout)
    assert result.returncode == 0 and report['result'] == 'pass', report
    assert report['synthetic_only'] and report['launcher']['inherited_environment'] is False
    assert report['launcher']['work_directory_removed'] is True
    assert len(report['gates']) == 7 and all(gate['status'] == 'passed' for gate in report['gates'])
    assert not re.search(r'staff_[A-Za-z0-9_-]{64}', result.stdout)
