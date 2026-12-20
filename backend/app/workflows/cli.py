"""Provision/revoke per-person staff credentials locally; never exposed as an LLM tool."""

import argparse

from app.core.config import settings
from app.workflows.auth import STAFF_ROLES, StaffIdentityStore
from app.workflows.models import WorkflowError


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', default=None)
    parser.add_argument('--clinic', default=getattr(settings, 'clinic_id', 'default'))
    commands = parser.add_subparsers(dest='command', required=True)
    add = commands.add_parser('add-user')
    add.add_argument('--id', required=True)
    add.add_argument('--role', choices=sorted(STAFF_ROLES), required=True)
    add.add_argument('--issuer')
    add.add_argument('--subject')
    revoke = commands.add_parser('revoke-user')
    revoke.add_argument('--id', required=True)
    rotate = commands.add_parser('rotate-token')
    rotate.add_argument('--id', required=True)
    commands.add_parser('list-users')
    args = parser.parse_args()
    store = StaffIdentityStore(args.database)
    try:
        if args.command == 'add-user':
            actor, token = store.create_user(args.id, args.role, args.clinic, issuer=args.issuer, subject=args.subject)
            print(f'Created {actor.role} identity {actor.id} in clinic {actor.clinic_id}.')
            if token:
                print('Personal bearer token (shown once; store securely):')
                print(token)
            else:
                print('OIDC subject enrolled; no local token was issued.')
        elif args.command == 'rotate-token':
            print('Replacement personal token (old token is now invalid; shown once):')
            print(store.rotate_token(args.id, args.clinic))
        elif args.command == 'revoke-user':
            store.revoke(args.id, args.clinic)
            print('Staff identity revoked.')
        else:
            for member in store.members(args.clinic):
                print(member['id'], member['role'])
    except WorkflowError as error:
        parser.exit(1, str(error) + '\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
