"""Capture installed legacy metadata without importing runtime settings in the caller process."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from app.business.compiler import Catalog
from app.profile_ids import ProfileId

BACKEND = Path(__file__).resolve().parents[2]


def export_catalog(profile: str) -> Catalog:
    if profile not in {p.value for p in ProfileId}:
        raise ValueError('Unknown installed business profile.')
    with tempfile.TemporaryDirectory(prefix='business-export-') as temp:
        root = Path(temp)
        work, home = root / 'work', root / 'home'
        work.mkdir()
        home.mkdir()
        env = {'PATH': os.defpath, 'HOME': str(home), 'PYTHONPATH': str(BACKEND),
               'PYTHONNOUSERSITE': '1', 'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONUTF8': '1',
               'BUSINESS_EXPORT_WORKDIR': str(work), 'BUSINESS_PROFILE': profile,
               'DATABASE_PATH': str(work / 'unused.db'), 'DATABASE_URL': '', 'EHR_BACKEND': 'sqlite',
               'CLINIC_ID': 'offline-export', 'CLINIC_TIMEZONE': 'UTC', 'DEPLOYMENT_MODE': 'development',
               'WORKFLOW_ENABLED': 'true', 'AUTOMATION_ENABLED': 'false', 'PHONE_CALLS_ENABLED': 'false',
               'OPENAI_BASE_URL': 'http://127.0.0.1:9', 'ANTHROPIC_BASE_URL': 'http://127.0.0.1:9'}
        try:
            child = subprocess.run([sys.executable, '-m', 'app.business._capture_legacy', profile],
                                   cwd=work, env=env, capture_output=True, text=True, timeout=60)
        except subprocess.SubprocessError:
            raise RuntimeError('Isolated legacy metadata capture did not complete. No catalog was accepted.') from None
        if child.returncode:
            raise RuntimeError('Isolated legacy metadata capture failed. No catalog was accepted.')
        try:
            data = json.loads(child.stdout)
        except ValueError:
            raise RuntimeError('Legacy metadata capture returned no valid catalog.') from None
    return Catalog.from_installed_metadata(data)
