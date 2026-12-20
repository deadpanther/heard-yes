"""Dedicated rehearsal process. Started by scripts/rehearse_pilot.py inside a new empty directory.

It exports the rehearsal settings before application settings exist, so no developer `.env`,
database or connector configuration can be selected. Prints only the redacted JSON report.
Exit status: 0 passed, 1 a gate failed, 2 refused to start (isolation), 3 rehearsal error.
"""
import json
import os
import sys
from pathlib import Path

from app.pilot.isolation import child_environment

WORKDIR_VARIABLE = 'PILOT_REHEARSAL_WORKDIR'


def _refuse(reason: str) -> int:
    print(json.dumps({'report': 'pilot-rehearsal', 'result': 'refused', 'synthetic_only': True,
                      'problems': [reason]}, indent=2))
    return 2


def main() -> int:
    workdir = Path.cwd().resolve()
    expected = os.environ.get(WORKDIR_VARIABLE)
    if not expected or Path(expected).resolve() != workdir:
        return _refuse(f'Start through scripts/rehearse_pilot.py: {WORKDIR_VARIABLE} must name the current directory.')
    if any(workdir.iterdir()):
        return _refuse('The rehearsal directory must be new and empty (no .env, database or other files).')
    os.environ.update(child_environment(workdir))
    from app.pilot.rehearsal import run  # settings are created here, from the exported environment only

    report, status = run(workdir)
    print(json.dumps(report, indent=2))
    return status


if __name__ == '__main__':
    sys.exit(main())
