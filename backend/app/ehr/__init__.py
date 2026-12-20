"""EHR integration: the port the agent needs, and adapters for the seeded SQLite mock and HL7 FHIR R4."""

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from app.core.clock import clinic_now
from app.core.config import Settings, settings
from app.ehr.port import EhrError, EhrNotFound, EhrPort, SlotUnavailable

__all__ = ["EhrError", "EhrNotFound", "EhrPort", "SlotUnavailable", "ehr_from_settings"]


def ehr_from_settings(config: Settings = settings, db_path: str | Path | None = None,
                      clock: Callable[[], datetime] = clinic_now) -> EhrPort:
    """The configured EHR backend (startup's config_errors has already validated the settings)."""
    if config.ehr_backend == "sqlite":
        from app.ehr.sqlite import SqliteEhr

        return SqliteEhr(db_path or config.database_path, clock)
    if config.ehr_backend != "fhir":
        raise ValueError("EHR_BACKEND must be sqlite or fhir.")
    from app.ehr.fhir.adapter import FhirEhr, allocate_app_id
    from app.ehr.fhir.auth import SmartBackendAuth
    from app.ehr.fhir.client import FhirClient

    auth = None
    if config.fhir_client_id:
        auth = SmartBackendAuth(config.fhir_base_url, config.fhir_client_id,
                                Path(config.fhir_private_key_path).read_bytes(), config.fhir_key_id,
                                config.fhir_scopes, timeout=config.fhir_timeout_seconds)
    client = FhirClient(config.fhir_base_url, auth, timeout=config.fhir_timeout_seconds)
    return FhirEhr(client, config.fhir_appointment_id_system,
                   allocate=lambda: allocate_app_id(db_path, config=config),
                   slot_management=config.fhir_slot_management)
