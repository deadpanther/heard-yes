"""One live business runtime per application store, including across separate containers.

Claims deliberately have no expiry. A lost connection or long model call must not let a second
process start a competing voice receiver. After a crash, recovery requires stopping the old
runtime and explicitly clearing its claim. Normal shutdown releases it after all users stop.
"""
from contextlib import closing
from datetime import UTC, datetime
from uuid import uuid4

from app.db.backend import begin_write
from app.db.database import connect


class RuntimeOwner:
    def __init__(self, db_path=None):
        self.db_path = db_path
        self.owner = uuid4().hex

    def acquire(self) -> None:
        with closing(connect(self.db_path)) as conn, conn:
            begin_write(conn)
            if conn.execute('SELECT owner FROM runtime_owner WHERE id=1').fetchone():
                raise RuntimeError('Another runtime owns this application store. Stop all old runtimes '
                                   'before using python -m app.core.runtime_owner recover. '
                                   'Claims never expire automatically.')
            conn.execute('INSERT INTO runtime_owner(id, owner, started_at) VALUES (1, ?, ?)',
                         (self.owner, datetime.now(UTC).isoformat()))

    def release(self) -> bool:
        return recover(self.owner, self.db_path)


def current(db_path=None) -> dict | None:
    with closing(connect(db_path)) as conn:
        row = conn.execute('SELECT owner, started_at FROM runtime_owner WHERE id=1').fetchone()
        return dict(row) if row else None


def recover(owner: str, db_path=None) -> bool:
    """Compare and clear an exact claim. Call only after its runtime has stopped."""
    with closing(connect(db_path)) as conn, conn:
        begin_write(conn)
        return conn.execute('DELETE FROM runtime_owner WHERE id=1 AND owner=?', (owner,)).rowcount == 1


def main() -> int:
    import argparse
    import json
    from app.db.backend import DB_ERRORS
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('status')
    recovery = commands.add_parser('recover')
    recovery.add_argument('--owner', required=True)
    recovery.add_argument('--confirm-all-runtimes-stopped', action='store_true', required=True)
    args = parser.parse_args()
    try:
        if args.command == 'status':
            print(json.dumps(current()))  # operational claim only; no DSN, credentials or patient data
            return 0
        if not recover(args.owner):
            print('Claim changed or is already clear. No record changed.')
            return 1
        print('Claim cleared. Start exactly one runtime for this business.')
        return 0
    except DB_ERRORS as error:
        print('Application store unavailable (' + type(error).__name__ + ').')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
