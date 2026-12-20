"""Evidence gates and the redacted, machine-readable rehearsal report."""
import json
from collections.abc import Callable
from datetime import UTC, datetime

SCOPE = ('Synthetic rehearsal evidence only: disposable fictional data, scripted model ports and a sandbox '
         'connector. It is not strong patient authentication and not a real-patient launch gate.')
NOT_VALIDATED = [
    'strong patient authentication (name and date of birth is a synthetic check only)',
    'live model providers and real model behavior (all model calls are scripted)',
    'vendor EHR or FHIR adapters (the seeded SQLite mock EHR is used)',
    'real message delivery, SMS/email/phone providers or delivery callbacks (sandbox.message only)',
    'voice, speech and telephony paths',
    'Postgres application storage and container deployment',
    'same-business active-active runtimes (unsupported) and crash recovery of a held runtime claim',
    'a staffed pilot with real patients, operator training and live-provider evidence',
]
PORTABILITY_LIMITS = [
    'SQLite only; Postgres stores need the coordinator-owned Postgres checks.',
    'The FastAPI lifespan is not entered; runtimes are composed from the same services so models stay scripted.',
    'The reminder due time is reached by moving the workflow clock forward, not by waiting in real time.',
    'Booking times depend on the seeded schedule relative to the current clock in CLINIC_TIMEZONE=UTC.',
]


def redact(report: dict, sensitive: set[str]) -> dict:
    """Keep failed-gate evidence useful without emitting the values that caused redaction to fail."""
    private = sorted((value for value in sensitive if value), key=len, reverse=True)
    def scrub(value):
        if isinstance(value, str):
            for secret in private:
                value = value.replace(secret, '[redacted]')
            return value
        if isinstance(value, dict):
            return {scrub(key): scrub(item) for key, item in value.items()}
        if isinstance(value, list):
            return [scrub(item) for item in value]
        return value
    return scrub(report)


class Recorder:
    def __init__(self):
        self.gates: list[dict] = []
        self.failed = False
        self.error: str | None = None
        self.started_at = datetime.now(UTC).isoformat(timespec='seconds')

    def gate(self, name: str, check: Callable[[], dict] | None) -> None:
        """Run one gate unless an earlier one failed. Failures record code-written messages or error types."""
        if self.failed or check is None:
            self.gates.append({'name': name, 'status': 'not_run'})
            return
        try:
            self.gates.append({'name': name, 'status': 'passed', 'evidence': check()})
        except AssertionError as failure:
            self.failed = True
            self.gates.append({'name': name, 'status': 'failed', 'reason': str(failure)})
        except Exception as error:
            self.failed = True
            self.gates.append({'name': name, 'status': 'failed', 'reason': 'Unexpected ' + type(error).__name__})

    def redaction_gate(self, report: dict, sensitive: set[str], log_lines: list[str]) -> None:
        """Always runs: the report and captured logs must not contain any synthetic secret or content."""
        text = json.dumps({**report, 'gates': self.gates}, ensure_ascii=False)
        def contains(value, content):
            return value in content or json.dumps(value, ensure_ascii=False)[1:-1] in content
        leaks = sum(1 for value in sensitive if value and contains(value, text))
        log_leaks = sum(1 for value in sensitive if value and any(contains(value, line) for line in log_lines))
        entry = {'name': 'report_redaction', 'evidence': {
            'values_checked': len(sensitive), 'log_records_scanned': len(log_lines),
            'report_matches': leaks, 'log_matches': log_leaks}}
        if leaks or log_leaks:
            self.failed = True
            self.gates.append({**entry, 'status': 'failed', 'reason': 'Sensitive synthetic values reached the report or logs.'})
        else:
            self.gates.append({**entry, 'status': 'passed'})

    def report(self, result: str, **extra) -> dict:
        return {'report': 'pilot-rehearsal', 'version': 1, 'result': result, 'synthetic_only': True, 'scope': SCOPE,
                'started_at': self.started_at, **({'error': self.error} if self.error else {}),
                **extra, 'gates': self.gates}
