#!/usr/bin/env python3
"""Export/compile phase-one OFFLINE metadata. Never activates a pack or accepts a catalog file.

From repository root: uv run --locked --project backend python scripts/business_pack.py --help
"""
import argparse
import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / 'backend'


def main() -> int:
    sys.path.insert(0, str(BACKEND))
    from app.profile_ids import ProfileId
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    export = commands.add_parser('export', help='Create a legacy pack and inspectable catalog snapshot')
    export.add_argument('profile', choices=[p.value for p in ProfileId])
    export.add_argument('--output', type=Path, required=True, help='New output directory; never overwritten')
    export.add_argument('--business-id')
    compile_command = commands.add_parser('compile', help='Compile against freshly captured installed metadata')
    compile_command.add_argument('pack', type=Path)
    compile_command.add_argument('--output', type=Path, required=True, help='New artifact file; never overwritten')
    args = parser.parse_args()
    from pydantic import ValidationError
    from app.business.contracts import Pack
    from app.business.compiler import CompileError, compile_pack, default_pack
    from app.business.legacy import export_catalog
    try:
        if args.command == 'export':
            catalog = export_catalog(args.profile)
            pack = default_pack(catalog, args.business_id)
            artifact = compile_pack(pack, catalog)
            args.output.mkdir(parents=True, mode=0o700, exist_ok=False)
            (args.output / 'catalog.json').write_text(json.dumps(catalog.as_dict(), indent=2) + '\n')
            (args.output / 'pack.json').write_text(pack.model_dump_json(indent=2) + '\n')
            (args.output / 'plan.json').write_bytes(artifact.json_bytes() + b'\n')
        else:
            with args.pack.open('rb') as source:
                raw = source.read(1_000_001)
            if len(raw) > 1_000_000:
                raise ValueError('Pack input exceeds 1 MB.')
            pack = Pack.model_validate_json(raw)
            catalog = export_catalog(pack.profile)
            artifact = compile_pack(pack, catalog)
            with args.output.open('xb') as out:
                out.write(artifact.json_bytes() + b'\n')
        print(json.dumps({'result': 'compiled', 'executable': False, 'artifact_digest': artifact.digest}))
        return 0
    except CompileError as error:
        print(json.dumps({'result': 'refused', 'diagnostics': error.diagnostics}))
    except ValidationError as error:
        # Extra-key locations can themselves contain authored secrets; emit only known schema names.
        from app.business import contracts
        known = {name for value in vars(contracts).values() if isinstance(value, type) and
                 issubclass(value, contracts.Strict) for name in value.model_fields}
        print(json.dumps({'result': 'refused', 'diagnostics': [
            {'path': '/'.join(str(p) if isinstance(p, int) or p in known else '<unknown-field>' for p in issue['loc']), 'code': issue['type']}
            for issue in error.errors(include_input=False, include_url=False)]}))
    except (OSError, RuntimeError, ValueError) as error:
        print(json.dumps({'result': 'refused', 'error': type(error).__name__}))
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
