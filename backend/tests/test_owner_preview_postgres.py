"""Preview isolation with real Postgres application storage and a local SQLite source."""
import os
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app.agent.business_setup import default_business
from app.agent.configuration import AgentConfigStore
from app.core.config import settings
from app.db.backend import is_postgres
from app.db.database import connect
from app.main import app
from app.workflows.auth import StaffIdentityStore
from tests.test_owner_diagnostics_preview import database_dump, no_external as no_external
from tests.test_postgres import pg as pg

pytestmark = pytest.mark.skipif(not os.environ.get('TEST_POSTGRES_DSN'),
                                reason='Requires the disposable Postgres harness')


def application_rows():
    with closing(connect()) as conn:
        assert is_postgres(conn)
        tables = [row[0] for row in conn.execute(
            'SELECT tablename FROM pg_tables WHERE schemaname=current_schema() ORDER BY tablename')]
        assert all(table.isidentifier() for table in tables)  # tables created by this disposable schema's migrations
        return {table: sorted([tuple(row) for row in conn.execute('SELECT * FROM ' + table)], key=repr)
                for table in tables}


def test_postgres_draft_preview_keeps_application_and_source_records_unchanged(pg, no_external, monkeypatch):
    for name, value in {'agent_model': 'demo', 'agent_role_models': {}, 'supervisor_model': None,
                        'scheduling_model': None, 'triage_model': None, 'staff_api_token': None,
                        'staff_oidc_issuer': None, 'openai_api_key': None, 'anthropic_api_key': None}.items():
        monkeypatch.setattr(settings, name, value)
    admin, token = StaffIdentityStore().create_user('preview-admin', 'admin', settings.clinic_id)
    store = AgentConfigStore()
    business = default_business('clinic').model_copy(update={
        'name': 'Saved PG Business', 'hours': 'Monday 09:00–17:00', 'address': '10 Synthetic Lane'})
    configuration = store.capture().configuration.model_copy(update={'workspace': business})
    store.save(admin, base_revision=0, configuration=configuration)
    draft = configuration.model_copy(update={'workspace': business.model_copy(update={'name': 'Unsaved PG Draft'})})
    before_app, before_source = application_rows(), database_dump(settings.database_path)
    response = TestClient(app).post('/staff/agent-config/preview', headers={'Authorization': 'Bearer ' + token},
        json={'base_revision': 1, 'configuration': draft.model_dump(mode='json')})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['mode'] == 'scripted_synthetic' and result['base_revision'] == 1
    assert [scenario['status'] for scenario in result['scenarios']] == ['passed'] * 3
    assert 'Unsaved PG Draft' in result['scenarios'][0]['transcript'][-1]['text']
    assert application_rows() == before_app
    assert database_dump(settings.database_path) == before_source
    assert store.view(admin)['revision'] == 1
    assert store.view(admin)['configuration']['workspace']['name'] == 'Saved PG Business'
