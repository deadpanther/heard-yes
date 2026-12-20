"""Bind the deployed app database to one clinic; a live EHR must not be silently repointed."""
from contextlib import closing
from app.db.backend import begin_write
from app.db.database import connect


def bind_clinic(clinic_id: str, db_path=None) -> None:
    with closing(connect(db_path)) as conn, conn:
        begin_write(conn)
        conn.execute('CREATE TABLE IF NOT EXISTS app_clinic (id INTEGER PRIMARY KEY CHECK(id=1), clinic_id TEXT NOT NULL)')
        row = conn.execute('SELECT clinic_id FROM app_clinic WHERE id=1').fetchone()
        if row and row['clinic_id'] != clinic_id:
            raise RuntimeError('DATABASE_PATH belongs to another clinic. Use a separate database for this deployment.')
        if row is None:
            app_data = any(conn.execute(f'SELECT 1 FROM {table} LIMIT 1').fetchone() for table in
                           ('sessions', 'patient_preferences', 'patient_interactions', 'escalation_tickets'))
            if clinic_id != 'default' and app_data:
                raise RuntimeError('Existing unbound application data belongs to the default clinic. Use a separate database.')
            conn.execute('INSERT INTO app_clinic (id,clinic_id) VALUES (1,?)', (clinic_id,))
