from app.db.backend import Record, parameters
import pytest
from app.workflows.models import Actor, WorkflowError
from app.workflows.service import WorkflowService
from app.core.config import Settings


def test_parameters_preserve_literals_comments_and_bound_values():
    assert parameters("SELECT '?' AS literal, ? AS value, '50%' AS pct -- ?\n") == (
        "SELECT '?' AS literal, %s AS value, '50%%' AS pct -- ?\n")
    assert parameters('SELECT "?", ? /* ? */') == 'SELECT "?", %s /* ? */'
    assert parameters("SELECT 'it''s ?', ?") == "SELECT 'it''s ?', %s"


def test_records_support_named_positional_mapping_and_value_iteration():
    row = Record(['id', 'name'], (1, 'Synthetic'))
    assert row[0] == row['id'] == 1
    assert dict(row) == {'id': 1, 'name': 'Synthetic'}
    assert tuple(row) == (1, 'Synthetic')


def test_workflow_json_cannot_poison_postgres_projection_with_a_null_character(db):
    service = WorkflowService(db)
    actor = Actor(id='operator', role='operator')
    with pytest.raises(WorkflowError, match='null character'):
        service.submit(actor, 'communication', {'recipient':'synthetic', 'body':'invalid\x00text', 'consent':True})
    assert service.list(actor) == []


def test_custom_fhir_configuration_keeps_its_own_counter_database(tmp_path):
    from contextlib import closing
    from app.db.database import connect
    from app.ehr.fhir.adapter import allocate_app_id
    path = tmp_path/'custom-counter.db'
    config = Settings(_env_file=None, database_path=str(path), database_url=None)
    assert allocate_app_id(config=config) == 'APT-00001'
    with closing(connect(path)) as conn:
        assert conn.execute('SELECT COUNT(*) FROM ehr_appointment_numbers').fetchone()[0] == 1


def test_postgres_url_is_never_created_as_a_sqlite_filename():
    from app.db.database import connect
    from app.core.checks import config_errors
    uri = 'postgresql://host/database'
    with pytest.raises(ValueError, match='DATABASE_URL'):
        connect(uri)
    assert any('DATABASE_PATH' in error and 'DATABASE_URL' in error for error in config_errors(
        Settings(_env_file=None, database_path=uri, database_url=None)))
