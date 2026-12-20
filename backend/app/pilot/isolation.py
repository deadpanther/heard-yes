"""The only configuration a rehearsal accepts, and the fail-closed check that enforces it.

Importing this module must not create application settings (the child sets its environment first).
"""
import re
from pathlib import Path

# Settings the rehearsal runs with. The child entry exports them before `app.core.config` loads.
SAFE_SETTINGS = {
    'database_url': None, 'deployment_mode': 'development', 'ehr_backend': 'sqlite',
    'business_profile': 'clinic', 'clinic_id': 'pilot-rehearsal', 'clinic_timezone': 'UTC',
    'workflow_enabled': True, 'automation_enabled': True, 'staff_alerts_enabled': False,
    'phone_calls_enabled': False, 'medication_workbench_enabled': False, 'integration_plugin_modules': [],
    'staff_api_token': None, 'staff_oidc_issuer': None, 'staff_oidc_audience': None, 'staff_oidc_jwks_url': None,
}
# Any credential- or endpoint-looking setting, including ones added later, must stay unset.
_SENSITIVE = re.compile(r'(token|secret|password|username|api_key|private_key|_sid$|credential|refresh|_url$|_host$|'
                        r'_from$|_recipient$|calendar_id|client_id|key_id|trunk_id|transfer_to)')
_ALLOWED_SET = frozenset({'cartesia_voice_id'})  # a public voice name, never used without a Cartesia key
# Provider SDKs read these directly; an accidental client call then fails locally instead of leaving.
SDK_ENV = {'ANTHROPIC_BASE_URL': 'http://127.0.0.1:9', 'OPENAI_BASE_URL': 'http://127.0.0.1:9'}
DATABASE_NAME = 'pilot.db'


class IsolationError(RuntimeError):
    """The rehearsal refused to start: its configuration could reach live data or a real connector."""


def child_environment(workdir: Path) -> dict[str, str]:
    """Environment variables the dedicated child process exports before creating settings."""
    env = {name.upper(): ('' if value is None else str(value).lower() if isinstance(value, bool) else
                          '[]' if value == [] else str(value))
           for name, value in SAFE_SETTINGS.items() if value is not None or name == 'database_url'}
    return {**env, **SDK_ENV, 'DATABASE_PATH': str(workdir / DATABASE_NAME), 'LOG_LEVEL': 'WARNING'}


def credential_fields(config) -> list[str]:
    """Names (never values) of settings that look like credentials or provider endpoints."""
    return sorted(name for name in type(config).model_fields
                  if _SENSITIVE.search(name) and name not in _ALLOWED_SET and name not in SAFE_SETTINGS)


def check(config, workdir: Path) -> list[str]:
    """Problems that make a rehearsal unsafe. Messages name settings, never their values."""
    problems = [f'{name.upper()} must be {value!r} for a rehearsal.' for name, value in SAFE_SETTINGS.items()
                if getattr(config, name, None) != value]
    problems += [f'{name.upper()} must be unset for a rehearsal.' for name in credential_fields(config)
                 if getattr(config, name, None)]
    database = Path(config.database_path).resolve()
    if database.parent != workdir.resolve() or database.name != DATABASE_NAME:
        problems.append('DATABASE_PATH must be the disposable rehearsal database in the fresh work directory.')
    elif database.exists():
        problems.append('The rehearsal database already exists; every run needs a new work directory.')
    return problems
