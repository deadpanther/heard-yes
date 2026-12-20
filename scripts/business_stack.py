#!/usr/bin/env python3
"""Generate an isolated, hostname-routed Compose stack from a non-secret business manifest."""
import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))

CADDY = 'caddy:2-alpine@sha256:78bd35025c7ba85961dd149ae670315129954e77abe2383ac47c89106b35ade9'
SLUG = re.compile(r'[a-z][a-z0-9-]{0,31}\Z')
DOMAIN = re.compile(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}\Z')


@dataclass(frozen=True)
class Business:
    id: str
    domain: str
    profile: str
    timezone: str
    backend_env: Path
    storage: str = 'sqlite'

    @property
    def prefix(self):
        return self.id.upper().replace('-', '_')


def load_manifest(path: Path) -> list[Business]:
    from app.profile_ids import ProfileId
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    data = json.loads(path.read_text())
    if not isinstance(data, dict) or set(data) != {'businesses'} or not isinstance(data['businesses'], list):
        raise ValueError('Manifest must contain a businesses list only.')
    if not 1 <= len(data['businesses']) <= 50:
        raise ValueError('Configure between 1 and 50 businesses.')
    result = []
    for item in data['businesses']:
        required = {'id', 'domain', 'profile', 'timezone', 'backend_env'}
        if (not isinstance(item, dict) or not required <= item.keys() or
                item.keys() - (required | {'storage'}) or not all(isinstance(v, str) for v in item.values())):
            raise ValueError('Business fields: id, domain, profile, timezone, backend_env, optional storage.')
        if not SLUG.fullmatch(item['id']) or not DOMAIN.fullmatch(item['domain']):
            raise ValueError('Use a lowercase business slug and an exact lowercase DNS hostname.')
        if item['profile'] not in set(ProfileId) or item.get('storage', 'sqlite') not in {'sqlite', 'postgres'}:
            raise ValueError('Unknown installed profile or storage (sqlite/postgres).')
        try:
            ZoneInfo(item['timezone'])
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError('Business timezone must be an IANA timezone.') from None
        if not item['backend_env'] or '\n' in item['backend_env'] or '$' in item['backend_env']:
            raise ValueError('backend_env must name a private environment file without interpolation.')
        env_path = (path.parent / item['backend_env']).resolve()
        # Never read a secret file. Compose checks its existence when the operator starts the stack.
        result.append(Business(**{**item, 'backend_env': env_path}))
    for field in ('id', 'domain', 'backend_env'):
        if len({getattr(business, field) for business in result}) != len(result):
            raise ValueError('Every business needs its own ' + field + '.')
    return result


def required(variable: str) -> str:
    return '${' + variable + ':?Set ' + variable + '}'


def generate(businesses: list[Business], output: Path) -> tuple[dict, str, str]:
    """Pure generator. The only routing key is the gateway's configured hostname."""
    logging = {'driver': 'json-file', 'options': {'max-size': '10m', 'max-file': '3'}}
    hardening = {'restart': 'unless-stopped', 'read_only': True, 'cap_drop': ['ALL'],
                 'security_opt': ['no-new-privileges:true'], 'init': True, 'logging': logging}
    gateway = {'image': CADDY, 'environment': {}, 'ports': ['80:80', '443:443', '443:443/udp'],
               'volumes': [str(output / 'Caddyfile') + ':/etc/caddy/Caddyfile:ro',
                           'caddy-data:/data', 'caddy-config:/config'],
               'networks': [], 'depends_on': {}, 'restart': 'unless-stopped',
               'security_opt': ['no-new-privileges:true'], 'logging': logging}
    config = {'name': 'voice-businesses', 'services': {'gateway': gateway}, 'networks': {},
              'volumes': {'caddy-data': {}, 'caddy-config': {}}}
    template = (ROOT / 'deploy/Caddyfile').read_text()
    global_options, site_template = template.split('{$APP_DOMAIN}', 1)
    sites, example = [global_options.rstrip()], ['# Private gateway credentials. Do not commit the populated file.']
    for business in businesses:
        prefix = business.prefix
        backend, frontend = 'backend-' + business.id, 'frontend-' + business.id
        network, volume = 'private-' + business.id, 'data-' + business.id
        edge = 'edge-' + business.id
        config['networks'][network] = {}
        config['networks'][edge] = {}
        gateway['networks'].append(edge)
        config['volumes'][volume] = {}
        config['services'][backend] = {**hardening, 'build': {'context': str(ROOT / 'backend')},
            'env_file': [str(business.backend_env)], 'environment': {
                'DEPLOYMENT_MODE': 'production', 'DEBUG': 'false', 'WEB_CONCURRENCY': '1',
                'CLINIC_ID': business.id, 'BUSINESS_PROFILE': business.profile,
                'CLINIC_TIMEZONE': business.timezone, 'DATABASE_PATH': '/app/data/ehr.db',
                # Override env_file: accidental reuse of a different business's URL must not select PG.
                'DATABASE_URL': required(prefix + '_DATABASE_URL') if business.storage == 'postgres' else '',
                'FORWARDED_ALLOW_IPS': '*'},
            'volumes': [volume + ':/app/data'], 'networks': [network], 'tmpfs': ['/tmp'],
            'stop_grace_period': '45s'}
        config['services'][frontend] = {**hardening, 'build': {'context': str(ROOT / 'frontend'), 'args': {
                'LIVEKIT_PUBLIC_URL': '${' + prefix + '_LIVEKIT_PUBLIC_URL:-wss://voice.example.invalid}',
                'NEXT_PUBLIC_BUSINESS_PROFILE': business.profile}},
            'environment': {'BACKEND_URL': 'http://' + backend + ':8000', 'TRUST_PROXY_HEADERS': 'true'},
            'depends_on': {backend: {'condition': 'service_healthy'}}, 'networks': [edge, network],
            'tmpfs': ['/tmp', '/app/.next/cache:uid=1000,gid=1000,mode=0755']}
        gateway['depends_on'][frontend] = {'condition': 'service_healthy'}
        for key in ('APP_USERNAME', 'APP_PASSWORD_HASH'):
            name = prefix + '_' + key
            gateway['environment'][name] = required(name)
            example.append(name + '=')
        if business.storage == 'postgres':
            example.append(prefix + '_DATABASE_URL=')
        example.append(prefix + '_LIVEKIT_PUBLIC_URL=wss://voice.example.invalid')
        site = site_template.replace('frontend:3000', frontend + ':3000')
        site = site.replace('env.APP_USERNAME', 'env.' + prefix + '_APP_USERNAME')
        site = site.replace('env.APP_PASSWORD_HASH', 'env.' + prefix + '_APP_PASSWORD_HASH')
        sites.append(business.domain + site.rstrip())
    # Caddy otherwise gives unmatched HTTP hosts an empty 200. Reject them explicitly.
    sites.append(':80 {\n\trespond "Unknown business." 404\n}')
    # Unknown TLS names have no certificate. No fallback business or header-selected tenant.
    return config, '\n\n'.join(sites) + '\n', '\n'.join(example) + '\n'


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--output', type=Path, required=True, help='A new private output directory')
    args = parser.parse_args()
    try:
        businesses = load_manifest(args.manifest.resolve())
        output = args.output.resolve()
        config, caddy, example = generate(businesses, output)
        output.mkdir(parents=True, mode=0o700, exist_ok=False)  # never overwrite an operator's edited stack
        (output / 'compose.json').write_text(json.dumps(config, indent=2) + '\n')
        (output / 'Caddyfile').write_text(caddy)
        (output / '.env.example').write_text(example)
        print('Generated compose.json, Caddyfile and .env.example. Review before starting services.')
        return 0
    except ValueError as error:
        print('Invalid manifest: ' + str(error))
        return 1
    except OSError as error:
        # Manifest validation errors describe fields, never file contents or runtime credentials.
        print('Stack generation failed: ' + type(error).__name__)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
