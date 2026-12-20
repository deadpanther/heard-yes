"""Serve disposable synthetic owner records on loopback; never load developer settings."""
import argparse
import json
import os
import signal
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory


def exit_cleanly(signum, _frame):
    # Uvicorn re-raises the original signal after graceful shutdown. Turn SIGTERM
    # into Python unwinding so the task-owned credential file and directory are removed.
    raise SystemExit(128 + signum)


signal.signal(signal.SIGTERM, exit_cleanly)
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--port', type=int, default=18003)
parser.add_argument('--credentials-file', type=Path)
args = parser.parse_args()
if not 1024 <= args.port <= 65535:
    parser.error('--port must be between 1024 and 65535')
project = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(project / 'backend'))
access_file = (args.credentials_file or project / 'dist' / 'owner-preview-access.json').resolve()
if access_file.exists():
    parser.error('The credential file already exists. Stop the previous preview and use a new private file.')
access_file.parent.mkdir(parents=True, exist_ok=True)
with TemporaryDirectory(prefix='ofd-owner-browser-') as directory:
    work = Path(directory) / 'work'
    work.mkdir()
    os.chdir(work)
    from app.pilot.isolation import child_environment
    os.environ.clear()
    os.environ.update({'PATH': os.defpath, 'HOME': directory, **child_environment(work),
                      'AGENT_MODEL': 'demo', 'SUPERVISOR_MODEL': 'demo', 'SCHEDULING_MODEL': 'demo',
                      'TRIAGE_MODEL': 'demo', 'AUTOMATION_ENABLED': 'false'})
    from app.agent.business_setup import BusinessDetails
    from app.agent.configuration import AgentConfigStore
    from app.agent.escalation import HumanEscalationQueue
    from app.agent.state import Claims, SessionState
    from app.core.config import settings
    from app.db.database import connect, init_db
    from app.workflows.auth import StaffIdentityStore
    from app.workflows.bootstrap import bind_clinic
    from app.workflows.service import WorkflowService
    init_db()
    bind_clinic(settings.clinic_id)
    identities = StaffIdentityStore()
    owner, owner_token = identities.create_user('preview-owner', 'admin', settings.clinic_id)
    _, alex = identities.create_user('alex-desk', 'operator', settings.clinic_id)
    _, casey = identities.create_user('casey-desk', 'operator', settings.clinic_id)
    store = AgentConfigStore()
    config = store.capture().configuration.model_copy(update={
        'workspace': BusinessDetails(industry='clinic', name='Harbor Preview Desk', address='10 Synthetic Lane', hours='Monday to Friday, 9 AM to 5 PM'),
        'greeting': 'Welcome to the synthetic Harbor preview.'})
    store.save(owner, base_revision=0, configuration=config)
    store.save(owner, base_revision=1, configuration=config.model_copy(update={'greeting': 'Welcome to Harbor Preview Desk.'}))
    queue = HumanEscalationQueue(persist=True)
    for first, last, urgency in [('Maria', 'Gonzalez', 'routine'), ('Taylor', 'Reed', 'urgent'), ('Alex', 'Morgan', 'emergency')]:
        state = SessionState.new('synthetic-browser-' + first.lower())
        state.identity.claims = Claims(first_name=first, last_name=last, phone='415 555 0142')
        queue.create_ticket(state, 'Synthetic owner preview request', urgency)
    workflows = WorkflowService(clinic_id=settings.clinic_id)
    task = workflows.submit(owner, 'communication', {'connector_id': 'sandbox.message', 'recipient': 'preview@example.test', 'body': 'Synthetic follow-up', 'consent': True})
    with closing(connect()) as conn, conn:
        body = json.loads(conn.execute('SELECT body FROM workflow_tasks WHERE id=?', (task.id,)).fetchone()[0])
        body['status'] = 'uncertain'
        conn.execute("UPDATE workflow_tasks SET status='uncertain',body=? WHERE id=?", (json.dumps(body), task.id))
    descriptor = os.open(access_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, 'w') as output:
            json.dump({'synthetic_only': True, 'fixture': 'owner-workspace', 'data_directory': str(work),
                       'owner': owner_token, 'alex': alex, 'casey': casey}, output)
        import uvicorn
        print(f'Disposable owner UI backend: {args.port}. Synthetic credentials saved privately in {access_file}.', flush=True)
        uvicorn.run('app.main:app', host='127.0.0.1', port=args.port, access_log=False, log_level='warning')
    finally:
        access_file.unlink(missing_ok=True)
