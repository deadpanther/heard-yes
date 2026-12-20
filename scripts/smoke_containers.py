#!/usr/bin/env python3
"""Exercise production containers with synthetic credentials, no paid calls, and isolated resources.

Build voice-agent-release-backend and voice-agent-release-frontend before running. All containers,
networks, and volumes created here belong to a unique temporary Compose project and are removed.
"""

import argparse
import base64
import hashlib
import hmac
import json
import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]

MEDICATION_FIXTURE = '''
import json
from contextlib import closing
from datetime import UTC, datetime, timedelta
from app.clinical.chart import initialize_synthetic_chart
from app.core.config import settings
from app.agent.escalation import HumanEscalationQueue
from app.agent.state import SessionState
from app.db.database import connect
from app.workflows.auth import StaffIdentityStore
initialize_synthetic_chart(settings.database_path)
with closing(connect(settings.database_path)) as conn, conn:
    conn.executemany('INSERT INTO clinical_resource_coverage VALUES (?,?)',
        [('PAT-1001', kind) for kind in ('MedicationRequest','MedicationStatement','AllergyIntolerance')])
    resource = {'resourceType':'MedicationRequest','id':'smoke-medication','meta':{'versionId':'1'},
        'subject':{'reference':'Patient/PAT-1001'},'status':'active',
        'medicationCodeableConcept':{'text':'Synthetic medication for container verification'}}
    conn.execute('INSERT INTO clinical_resources VALUES (?,?,?,?)',
        ('PAT-1001','MedicationRequest','smoke-medication',json.dumps(resource)))
store = StaffIdentityStore()
identities = {role:store.create_user('smoke-'+role,role,'default')[1] for role in ('nurse','clinician')}
start = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=2)
end = start + timedelta(minutes=30)
with closing(connect(settings.database_path)) as conn, conn:
    conn.execute("INSERT INTO appointments(app_id,patient_id,doc_id,start_time,end_time,location,status,created_at) "
        "VALUES ('APT-80001','PAT-1001','DOC-001',?,?,'Synthetic office','scheduled',?)",
        (start.replace(tzinfo=None).isoformat(), end.replace(tzinfo=None).isoformat(), datetime.now(UTC).isoformat()))
identities.update(start=start.isoformat(), end=end.isoformat(),
    ticket=HumanEscalationQueue(persist=True).create_ticket(SessionState.new('synthetic-smoke-session'), 'Synthetic request', 'routine')['ticket_id'],
    alert_ticket=HumanEscalationQueue(persist=True).create_ticket(SessionState.new('synthetic-alert-session'), 'Private synthetic staff-alert case', 'routine')['ticket_id'])
print(json.dumps(identities))
'''


def run(*args, **kwargs):
    try:
        return subprocess.check_output(args, text=True, stderr=subprocess.PIPE, **kwargs)
    except subprocess.CalledProcessError as error:
        raise RuntimeError(f"Container command failed: {error.stderr.strip()}") from None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--postgres', action='store_true', help='Exercise the optional private Postgres app store')
    args = parser.parse_args()
    project = "voice-smoke-" + uuid4().hex[:10]
    caddy = "caddy:2-alpine@sha256:78bd35025c7ba85961dd149ae670315129954e77abe2383ac47c89106b35ade9"
    password = "offline-smoke-only"
    hashed = run("docker", "run", "--rm", caddy, "caddy", "hash-password", "--plaintext", password).strip()
    token = "smoke-only-" + uuid4().hex + uuid4().hex
    with tempfile.TemporaryDirectory(prefix="voice-release-") as temp:
        temp = Path(temp)
        backend_env = temp / "backend.env"
        backend_env.write_text(f"ANTHROPIC_API_KEY=offline-smoke-only\nSTAFF_API_TOKEN={token}\n"
                               "RATE_LIMIT_SESSIONS_PER_MINUTE=2\nMEDICATION_WORKBENCH_ENABLED=true\n"
                               "AUTOMATION_ENABLED=true\nAUTOMATION_POLL_SECONDS=1\n"
                               "STAFF_ALERTS_ENABLED=true\nSTAFF_ALERT_CONNECTOR=sandbox.message\nSTAFF_ALERT_RECIPIENT=synthetic-staff-inbox\n"
                               "TWILIO_INBOUND_CALLBACK_URL=https://clinic.test/api/webhooks/twilio/inbound\n"
                               "TWILIO_AUTH_TOKEN=offline-twilio-auth-only\nTWILIO_FROM=+15550100000\nTWILIO_ACCOUNT_SID=ACaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n")
        pg_password = 'synthetic-' + uuid4().hex
        pg_url = 'postgresql://app:' + pg_password + '@postgres:5432/app'
        if args.postgres:
            with backend_env.open('a') as output:
                output.write('DATABASE_URL='+pg_url+'\n')
        env = {**os.environ, "APP_DOMAIN": "http://localhost", "APP_USERNAME": "smoke",
               "APP_PASSWORD_HASH": hashed, "CLINIC_TIMEZONE": "UTC", "BACKEND_ENV_FILE": str(backend_env)}
        if args.postgres:
            env.update(DATABASE_URL=pg_url, POSTGRES_PASSWORD=pg_password, POSTGRES_ADMIN_PASSWORD='synthetic-admin-'+uuid4().hex)
        base = ["docker", "compose", "--project-name", project]
        files = ['-f', str(ROOT/'compose.production.yml')]
        if args.postgres:
            files += ['-f', str(ROOT/'compose.postgres.yml')]
        config = json.loads(run(*base, *files, "config", "--format", "json", env=env))
        if args.postgres:
            assert not config['services']['postgres'].get('ports'), 'Postgres must remain private'
        config["services"]["backend"]["image"] = "voice-agent-release-backend"
        config["services"]["frontend"]["image"] = "voice-agent-release-frontend"
        config['networks']['services']['internal'] = True  # synthetic providers only; backend cannot reach the internet
        config["services"]["gateway"]["ports"] = [{"target": 80, "published": "0", "host_ip": "127.0.0.1", "protocol": "tcp"}]
        for name in ("backend", "frontend"):
            assert not config["services"][name].get("ports"), "Application ports must stay private"
            config["services"][name].pop("build", None)
        smoke = temp / "compose.json"
        smoke.write_text(json.dumps(config))
        compose = [*base, "-f", str(smoke)]
        try:
            run(*compose, "up", "-d", "--no-build", env=env)
            port = run(*compose, "port", "gateway", "80", env=env).strip().rsplit(":", 1)[1]
            origin = f"http://127.0.0.1:{port}"

            def request(path, auth=None, method="GET", extra=None, payload=None, form=None):
                headers = {"Host": "localhost", **(extra or {})}
                if auth:
                    headers["Authorization"] = auth
                data = None if payload is None else json.dumps(payload).encode()
                if data is not None:
                    headers['Content-Type'] = 'application/json'
                if form is not None:
                    data = urllib.parse.urlencode(form).encode()
                    headers['Content-Type'] = 'application/x-www-form-urlencoded'
                req = urllib.request.Request(origin + path, headers=headers, method=method, data=data)
                try:
                    with urllib.request.urlopen(req, timeout=5) as result:
                        return result.status, result.read()
                except urllib.error.HTTPError as error:
                    return error.code, error.read()

            for _ in range(60):
                try:
                    if request("/")[0] == 401:
                        break
                except (OSError, urllib.error.URLError):
                    pass
                time.sleep(1)
            else:
                raise RuntimeError("Gateway did not become ready")
            basic = "Basic " + base64.b64encode(f"smoke:{password}".encode()).decode()
            assert request("/")[0] == 401
            assert request("/api/chat/sessions", method="POST")[0] == 401
            assert request("/", basic)[0] == 200
            status, body = request("/api/chat/sessions", basic, "POST")
            assert status == 200 and json.loads(body)["session_id"]
            synthetic_session = json.loads(body)['session_id']
            assert request(f'/api/chat/sessions/{synthetic_session}/messages', basic, 'POST',
                           payload={'message':'invalid\x00text'})[0] == 422
            assert request("/api/chat/sessions", basic, "POST", {"X-Forwarded-For": "192.0.2.1"})[0] == 200
            assert request("/api/chat/sessions", basic, "POST", {"X-Forwarded-For": "192.0.2.2"})[0] == 429
            assert request("/api/staff/tickets")[0] == 401
            assert request("/api/staff/tickets", "Bearer " + token)[0] == 200
            assert request('/workbench', basic)[0] == 200
            identities = json.loads(run(*compose, 'exec', '-T', 'backend', 'python', '-c', MEDICATION_FIXTURE, env=env))
            nurse, doctor = ('Bearer ' + identities[role] for role in ('nurse', 'clinician'))
            status, body = request('/api/staff/workflows', 'Bearer ' + token, 'POST', payload={
                'kind': 'medication_review', 'patient_id': 'PAT-1001', 'payload': {'request': 'Reconcile synthetic sources'}})
            assert status == 201
            task = json.loads(body)
            path = '/api/staff/workflows/' + task['id']
            status, body = request(path + '/medication-snapshot', nurse, 'POST', payload={'revision': task['revision']})
            assert status == 200
            snapshot = json.loads(body)
            assert len(snapshot['medications']) == 1 and not snapshot['unavailable']
            payload = {**task['payload'], 'reconciliation': {'snapshot_id': snapshot['id'],
                'reviews': [{'source_reference': source['source_reference'], 'disposition': 'taking_as_listed'}
                            for source in snapshot['medications']], 'allergies_reviewed': True}}
            status, body = request(path + '/revise', nurse, 'POST', payload={'revision': task['revision'], 'payload': payload})
            assert status == 200
            revised = json.loads(body)
            assert request(path + '/decision', nurse, 'POST', payload={'revision': revised['revision'], 'decision': 'approve'})[0] == 403
            status, body = request(path + '/decision', doctor, 'POST', payload={'revision': revised['revision'], 'decision': 'approve'})
            assert status == 200
            approved = json.loads(body)
            status, body = request(path + '/execute', doctor, 'POST', payload={'revision': approved['revision']})
            assert status == 200
            completed = json.loads(body)
            assert completed['status'] == 'completed' and 'No prescription' in completed['receipt']['summary']
            status, body = request(path + f"/medication-snapshot?revision={completed['revision']}", doctor)
            assert status == 200
            evidence = json.loads(body)
            assert evidence['snapshot']['id'] == snapshot['id']
            assert evidence['snapshot']['medications'][0]['label'] == 'Synthetic medication for container verification'
            assert evidence['reconciliation']['reviews'][0]['disposition'] == 'taking_as_listed'
            status, body = request(path, 'Bearer ' + token)
            assert status == 200 and 'reconciliation' not in json.loads(body)['payload']
            status, body = request('/api/staff/tickets/' + identities['ticket'], nurse)
            assert status == 200
            revision = json.loads(body)['revision']
            status, body = request('/api/staff/tickets/' + identities['ticket'] + '/acknowledge', nurse, 'POST',
                                   payload={'revision': revision})
            assert status == 200 and json.loads(body)['acknowledged_by'] == 'smoke-nurse'
            status, body = request('/api/staff/workflows', nurse, 'POST', payload={
                'kind': 'communication', 'patient_id': 'PAT-1001', 'payload': {
                    'connector_id': 'sandbox.message', 'recipient': 'synthetic-recipient', 'body': 'Synthetic reminder',
                    'consent': True, 'appointment_id': 'APT-80001', 'start_time': identities['start'], 'end_time': identities['end']}})
            assert status == 201
            reminder = json.loads(body)
            reminder_path = '/api/staff/workflows/' + reminder['id']
            status, body = request(reminder_path + '/decision', nurse, 'POST', payload={'revision': reminder['revision'], 'decision': 'approve'})
            assert status == 200
            reminder = json.loads(body)
            from datetime import UTC, datetime, timedelta
            status, body = request(reminder_path + '/schedule', nurse, 'POST', payload={
                'revision': reminder['revision'], 'due_at': (datetime.now(UTC) + timedelta(seconds=3)).isoformat()})
            assert status == 200 and json.loads(body)['status'] == 'scheduled'
            for _ in range(30):
                status, body = request(reminder_path, nurse)
                assert status == 200
                result = json.loads(body)
                if result['status'] == 'completed':
                    break
                time.sleep(0.5)
            else:
                raise RuntimeError('The durable worker did not complete the synthetic reminder')
            assert result['receipt']['status'] == 'sandboxed'
            status, body = request('/api/staff/communication-preferences/PAT-1001', nurse, 'POST', payload={
                'connector_id': 'sandbox.message', 'opted_out': True, 'note': 'Synthetic opt-out verification'})
            assert status == 200 and json.loads(body)['opted_out'] is True
            status, body = request('/api/staff/workflows', nurse, 'POST', payload={
                'kind': 'communication', 'patient_id': 'PAT-1001', 'payload': {
                    'connector_id': 'sandbox.message', 'recipient': 'synthetic-recipient', 'body': 'Must be blocked by opt-out', 'consent': True}})
            assert status == 201
            blocked = json.loads(body)
            blocked_path = '/api/staff/workflows/' + blocked['id']
            status, body = request(blocked_path + '/decision', nurse, 'POST', payload={'revision': blocked['revision'], 'decision': 'approve'})
            assert status == 200
            assert request(blocked_path + '/execute', nurse, 'POST', payload={'revision': json.loads(body)['revision']})[0] == 422
            for _ in range(30):
                status, body = request('/api/staff/workflows?kind=communication', nurse)
                assert status == 200
                alerts = [task for task in json.loads(body)['tasks'] if task['created_by'] == 'automation:staff-alert'
                          and identities['alert_ticket'] in task['payload']['body'] and task['status'] == 'completed']
                if alerts:
                    break
                time.sleep(0.5)
            else:
                raise RuntimeError('The generic staff-alert policy did not produce a sandbox receipt')
            assert alerts[0]['receipt']['status'] == 'sandboxed'
            assert 'Private synthetic' not in alerts[0]['payload']['body'] and 'synthetic-alert-session' not in alerts[0]['payload']['body']
            form = {'MessageSid': 'SM'+'c'*32, 'AccountSid': 'AC'+'a'*32, 'From': '+15550100001',
                    'To': '+15550100000', 'Body': 'STOP', 'OptOutType': 'STOP'}
            signed = 'https://clinic.test/api/webhooks/twilio/inbound' + ''.join(key+form[key] for key in sorted(form))
            signature = base64.b64encode(hmac.new(b'offline-twilio-auth-only', signed.encode(), hashlib.sha1).digest()).decode()
            status, body = request('/api/webhooks/twilio/inbound', method='POST', form=form,
                                   extra={'X-Twilio-Signature': signature})
            assert status == 200 and body == b'<Response/>'
            status, body = request('/api/staff/workflows', nurse, 'POST', payload={'kind': 'communication',
                'payload': {'connector_id': 'twilio.sms', 'recipient': form['From'], 'body': 'Must never be sent', 'consent': True}})
            assert status == 201
            sms = json.loads(body)
            sms_path = '/api/staff/workflows/' + sms['id']
            status, body = request(sms_path+'/decision', nurse, 'POST', payload={'revision': sms['revision'], 'decision': 'approve'})
            assert status == 200
            approved_revision = json.loads(body)['revision']
            status, body = request(sms_path+'/execute', nurse, 'POST', payload={'revision': approved_revision})
            assert status == 422 and 'suppressed' in json.loads(body)['detail']
            assert request("/api/ready", basic)[0] == 404
            ready = run(*compose, "exec", "-T", "backend", "python", "-c",
                        "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/ready').status)", env=env)
            assert ready.strip() == "200"
            run(*compose, "stop", "frontend", env=env)
            probe = "synthetic-session-must-not-appear-in-logs"
            assert request(f"/api/chat/sessions/{probe}/messages", basic, "POST")[0] == 502
            logs = run(*compose, "logs", "--no-color", "gateway", env=env)
            assert probe not in logs, "Gateway error logs must not contain session credentials"
            print("Container smoke passed: gateway, private apps, rate limits, staff auth and acknowledgement, medication review, scheduled reminders, staff alerts, channel and signed inbound SMS opt-outs, readiness, private logs.", flush=True)
        except Exception:
            logs = run(*compose, "logs", "--no-color", "--tail", "80", env=env)
            (ROOT / "dist").mkdir(exist_ok=True)
            (ROOT / "dist" / "container-smoke-failure.log").write_text(logs)
            raise
        finally:
            subprocess.run([*compose, "down", "--volumes", "--remove-orphans"], env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)


if __name__ == "__main__":
    main()
