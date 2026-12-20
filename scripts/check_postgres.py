#!/usr/bin/env python3
"""Run the backend suite with real Postgres contracts on an isolated disposable container."""
import argparse
import os
import subprocess
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
IMAGE = 'postgres:18-alpine@sha256:123b17998ccaf47e53b502e8c6a1e79afd8f579c6f3eec83c563da026f957395'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--contracts-only', action='store_true', help='Run only the real Postgres contract module')
    args = parser.parse_args()
    name = 'voice-pg-check-' + uuid4().hex[:12]
    password = 'synthetic-' + uuid4().hex
    admin_password = 'synthetic-admin-' + uuid4().hex
    try:
        subprocess.run(['docker','run','-d','--name',name,'-p','127.0.0.1::5432',
                        '-e','POSTGRES_USER=postgres','-e','POSTGRES_DB=app',
                        '-e','POSTGRES_PASSWORD='+admin_password,'-e','APP_DATABASE_PASSWORD='+password,
                        '-v',str(ROOT/'deploy/postgres-init.sh')+':/docker-entrypoint-initdb.d/10-app-role.sh:ro',
                        IMAGE],check=True,stdout=subprocess.DEVNULL)
        # pg_isready waits inside this container only; unrelated databases and services are untouched.
        subprocess.run(['docker','exec',name,'sh','-c',
                        'for n in $(seq 1 30); do pg_isready -h 127.0.0.1 -U app -d app >/dev/null 2>&1 && exit 0; sleep 1; done; exit 1'],check=True)
        address = subprocess.check_output(['docker','port',name,'5432'],text=True).strip()
        port = address.rsplit(':',1)[1]
        env = {**os.environ, 'TEST_POSTGRES_DSN':f'postgresql://app:{password}@127.0.0.1:{port}/app',
               'TEST_POSTGRES_ADMIN_DSN':f'postgresql://postgres:{admin_password}@127.0.0.1:{port}/app'}
        # Full ordinary suite remains SQLite-based; the Postgres contract module uses real schemas.
        targets = ['tests/test_postgres.py', 'tests/test_callback_postgres.py', 'tests/test_team_admin_postgres.py',
                   'tests/test_booking_policy_postgres.py',
                   'tests/test_owner_preview_postgres.py'] if args.contracts_only else ['tests','evals','connector_sdk']
        return subprocess.run(['uv','run','--locked','pytest','-q',*targets],cwd=ROOT/'backend',env=env).returncode
    except Exception:
        logs = subprocess.run(['docker','logs',name],capture_output=True,text=True)
        (ROOT/'dist').mkdir(exist_ok=True)
        (ROOT/'dist/postgres-check-failure.log').write_text(logs.stdout+logs.stderr)
        print('Postgres setup failed; private diagnostics saved to dist/postgres-check-failure.log',flush=True)
        raise
    finally:
        subprocess.run(['docker','rm','-f','-v',name],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)


if __name__ == '__main__':
    raise SystemExit(main())
