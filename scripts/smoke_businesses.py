#!/usr/bin/env python3
"""Prove hostname, session, staff, profile and network isolation on two synthetic businesses.

Defaults to clinic/salon; --profiles selects any two installed profiles. Requires the shared
voice-agent-release-backend and voice-agent-release-<profile>-frontend images (clinic uses
voice-agent-release-frontend). No paid provider calls or existing volumes are used.
"""
import argparse
import base64
import json
import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from uuid import uuid4

from business_stack import CADDY, generate, load_manifest
from smoke_containers import run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profiles', nargs=2, default=['clinic', 'salon'], choices=['clinic', 'salon', 'restaurant', 'bar', 'school', 'university'])
    profiles = parser.parse_args().profiles
    if len(set(profiles)) != 2:
        parser.error('Choose two distinct business profiles.')
    first, second = profiles
    wordmarks = {'clinic': 'meridian', 'salon': 'lumen', 'restaurant': 'juniper', 'bar': 'lantern', 'school': 'cedar grove', 'university': 'northbridge'}
    project = 'business-smoke-' + uuid4().hex[:10]
    password = 'offline-business-smoke-only'
    hashed = run('docker', 'run', '--rm', CADDY, 'caddy', 'hash-password', '--plaintext', password).strip()
    with tempfile.TemporaryDirectory(prefix='business-smoke-') as directory:
        root = Path(directory)
        env = {**os.environ}
        tokens, businesses = {}, []
        for name in profiles:
            tokens[name] = 'synthetic-staff-' + uuid4().hex + uuid4().hex
            (root / (name + '.env')).write_text('ANTHROPIC_API_KEY=offline-business-only\n'
                'STAFF_API_TOKEN=' + tokens[name] + '\nWORKFLOW_ENABLED=true\nRATE_LIMIT_SESSIONS_PER_MINUTE=2\n')
            businesses.append({'id': name, 'domain': name + '.example.invalid', 'profile': name,
                               'timezone': 'UTC', 'backend_env': name + '.env'})
            env[name.upper() + '_APP_USERNAME'] = name
            env[name.upper() + '_APP_PASSWORD_HASH'] = hashed
        manifest = root / 'businesses.json'
        manifest.write_text(json.dumps({'businesses': businesses}))
        config, caddy, _ = generate(load_manifest(manifest), root)
        # TLS/ACME is not exercised offline. Exact host matching, proxy rules and auth are unchanged.
        for business in businesses:
            caddy = caddy.replace(business['domain'] + ' {', 'http://' + business['domain'] + ' {')
        (root / 'Caddyfile').write_text(caddy)
        for name in profiles:
            backend, frontend = config['services']['backend-' + name], config['services']['frontend-' + name]
            backend['image'] = 'voice-agent-release-backend'
            frontend['image'] = 'voice-agent-release-frontend' if name == 'clinic' else 'voice-agent-release-' + name + '-frontend'
            backend.pop('build')
            frontend.pop('build')
            assert not backend.get('ports') and not frontend.get('ports')
            config['networks']['private-' + name]['internal'] = True  # backend has no provider egress
        config['services']['gateway']['ports'] = ['127.0.0.1::80']
        compose_file = root / 'compose.json'
        compose_file.write_text(json.dumps(config))
        compose = ['docker', 'compose', '--project-name', project, '-f', str(compose_file)]
        try:
            run(*compose, 'up', '-d', '--no-build', env=env)
            port = run(*compose, 'port', 'gateway', '80', env=env).strip().rsplit(':', 1)[1]
            origin = 'http://127.0.0.1:' + port

            def request(business, path='/', *, auth=None, method='GET', headers=None, payload=None):
                extra = {'Host': business + '.example.invalid', **(headers or {})}
                if auth:
                    extra['Authorization'] = auth
                if payload is not None:
                    extra['Content-Type'] = 'application/json'
                req = urllib.request.Request(origin + path, method=method, headers=extra,
                    data=json.dumps(payload).encode() if payload is not None else None)
                try:
                    with urllib.request.urlopen(req, timeout=5) as result:
                        return result.status, result.read().decode()
                except urllib.error.HTTPError as error:
                    return error.code, error.read().decode()

            def basic(name):
                return 'Basic ' + base64.b64encode((name + ':' + password).encode()).decode()

            for _ in range(60):
                try:
                    if all(request(name)[0] == 401 for name in tokens):
                        break
                except (OSError, urllib.error.URLError):
                    pass
                time.sleep(1)
            else:
                raise RuntimeError('Two-business gateway did not become ready')
            assert request('unknown')[0] in {404, 421}
            for name in profiles:
                wordmark = wordmarks[name]
                other = second if name == first else first
                assert request(name, auth=basic(other))[0] == 401
                status, body = request(name, auth=basic(name))
                assert status == 200 and wordmark in body.lower(), 'Frontend profile mismatch'
                for page in ('/workbench', '/staff', '/admin', '/client'):
                    status, staff_page = request(name, page, auth=basic(name))
                    assert status == 200 and wordmark in staff_page.lower(), 'Staff profile mismatch'
                    if name != 'clinic':
                        assert 'Meridian Health' not in staff_page and 'Patient reference' not in staff_page
                staff = '/api/staff/tickets'
                assert request(name, staff, auth='Bearer ' + tokens[name])[0] == 200
                assert request(other, staff, auth='Bearer ' + tokens[name])[0] == 401
                status, body = request(name, '/api/chat/sessions', auth=basic(name), method='POST')
                assert status == 200
                session = json.loads(body)['session_id']
                own = '/api/chat/sessions/' + session + '/requests'
                assert request(name, own, auth=basic(name))[0] == 200
                assert request(other, own, auth=basic(other))[0] == 404
                # Tenant-looking headers cannot select a different backend or recover its session.
                assert request(other, own, auth=basic(other), headers={'X-Business-ID': name,
                    'X-Tenant-ID': name, 'X-Forwarded-Host': name + '.example.invalid'})[0] == 404
                assert request(other, '/api/chat/sessions/' + session + '/messages', auth=basic(other),
                               method='POST', payload={'message': 'synthetic'})[0] == 404
                assert request(name, '/api/chat/sessions', auth=basic(name), method='POST')[0] == 200
                assert request(name, '/api/chat/sessions', auth=basic(name), method='POST')[0] == 429
                # The other business still has its own two-token allowance until its loop runs.
            # No backend shares a network or mounted volume with the other business's services.
            for left, right in (('backend-' + first, 'backend-' + second), ('frontend-' + first, 'frontend-' + second)):
                assert not set(config['services'][left]['networks']) & set(config['services'][right]['networks'])
            # A second runtime using the same production store must fail before serving or sending.
            duplicate = subprocess.run([*compose, 'run', '--rm', '--no-deps', 'backend-' + first,
                'python', '-c', 'import asyncio\nfrom app.main import app, lifespan\n'
                'async def probe():\n    async with lifespan(app):\n'
                '        raise AssertionError("A competing runtime started")\nasyncio.run(probe())'],
                env=env, capture_output=True, text=True)
            assert duplicate.returncode != 0 and 'Another runtime owns' in duplicate.stderr
            # Clean restart releases its claim; the durable request budget survives that restart.
            run(*compose, 'restart', 'backend-' + first, env=env)
            for _ in range(30):
                try:
                    status = request(first, '/api/chat/sessions', auth=basic(first), method='POST')[0]
                    if status == 429:
                        break
                    assert status in {502, 503}, 'Restart reset a durable budget'
                except (OSError, urllib.error.URLError):
                    pass
                time.sleep(0.2)
            else:
                raise RuntimeError('Restarted business did not retain its request budget')
            print('Two-business smoke (' + ', '.join(profiles) + ') passed: host/auth/session/profile/network isolation, duplicate runtime refusal, durable budget restart.')
        finally:
            subprocess.run([*compose, 'down', '--volumes', '--remove-orphans'], env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == '__main__':
    main()
