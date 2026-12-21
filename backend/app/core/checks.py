"""Startup and readiness checks on configuration. Messages name settings, never their values
(except plain numbers, which are not secret)."""

import os
import re
import sys
from collections.abc import Sequence
from zoneinfo import ZoneInfo
from urllib.parse import urlsplit

from app.profiles import profiles

from app.agent.llm.factory import parse_spec
from app.core.config import Settings
from app.voice import providers

# Numbers that must be > 0 or >= 0. Read with getattr so a setting renamed elsewhere skips its
# check instead of crashing startup.
STAFF_ALERT_BUILTINS = ('sandbox.message', 'twilio.sms', 'smtp.email')
_POSITIVE = ("hold_minutes", "max_verification_attempts", "session_cache_size", "session_idle_ttl_seconds",
             "memory_retention_days", "triage_timeout_seconds", "tts_timeout_seconds", "tts_sample_rate",
             "voice_idle_timeout_seconds", "barge_in_min_words", "phone_max_concurrent_calls", "phone_max_call_seconds", "max_request_body_bytes", "fhir_timeout_seconds", "integration_timeout_seconds")
_NON_NEGATIVE = ("turn_end_grace_ms", "turn_end_grace_connector_ms", "rate_limit_messages_per_minute",
                 "rate_limit_tts_per_minute", "rate_limit_voice_per_minute", "rate_limit_sessions_per_minute",
                 "rate_limit_staff_per_minute", "rate_limit_webhooks_per_minute")
_RANGES = {"deepgram_eot_threshold": (0.5, 1.0), "deepgram_eot_timeout_ms": (500, 60000)}  # None = default

_KEY_FOR_PROVIDER = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}
# The staff token guards patient data behind a shared proxy IP, so its length is the brute-force defence.
MIN_STAFF_TOKEN_CHARS = 32


def model_specs(s: Settings) -> list[str]:
    return [m for m in (s.agent_model, s.supervisor_model, s.scheduling_model, s.triage_model, *s.agent_role_models.values()) if m]


def config_errors(s: Settings) -> list[str]:
    """Settings that would make the app misbehave. Startup refuses to run with any of these."""
    errors = []
    for load in (providers.speech_to_text, providers.text_to_speech):
        try:
            load(s)
        except providers.ProviderError as e:
            errors.append(str(e))
    if s.database_path.lower().startswith(('postgres:', 'postgresql:')):
        errors.append('DATABASE_PATH is a SQLite file path. Put a Postgres URL in DATABASE_URL instead.')
    if s.database_url is not None:
        try:
            database = urlsplit(s.database_url.get_secret_value())
            valid = database.scheme in {'postgres', 'postgresql'} and bool(database.hostname) and not database.fragment
        except ValueError:
            valid = False
        if not valid:
            errors.append('DATABASE_URL must be a PostgreSQL URL; credentials must stay in the runtime secret store.')
    for spec in model_specs(s):
        try:
            parse_spec(spec)
        except ValueError as e:
            errors.append(str(e))
    for name in _POSITIVE:
        if (value := getattr(s, name, None)) is not None and not value > 0:
            errors.append(f"{name.upper()} must be greater than 0 (got {value}).")
    for name in _NON_NEGATIVE:
        if (value := getattr(s, name, None)) is not None and value < 0:
            errors.append(f"{name.upper()} must be 0 or more (got {value}).")
    for name, (low, high) in _RANGES.items():
        if (value := getattr(s, name, None)) is not None and not low <= value <= high:
            errors.append(f"{name.upper()} must be between {low} and {high} (got {value}).")
    token = getattr(s, "staff_api_token", None)
    if token is not None and 0 < len(token.get_secret_value()) < MIN_STAFF_TOKEN_CHARS:
        errors.append(f"STAFF_API_TOKEN must be at least {MIN_STAFF_TOKEN_CHARS} characters (e.g. openssl rand -hex 32).")
    if tz := getattr(s, "clinic_timezone", None):
        try:
            ZoneInfo(tz)
        except (ValueError, KeyError):  # ZoneInfoNotFoundError is a KeyError
            errors.append("CLINIC_TIMEZONE must be an IANA time zone name such as America/New_York.")
    if any(not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*', name) for name in s.integration_plugin_modules):
        errors.append('INTEGRATION_PLUGIN_MODULES must contain installed Python module names, never paths or URLs.')
    oidc = (s.staff_oidc_issuer, s.staff_oidc_audience, s.staff_oidc_jwks_url)
    if any(oidc) and not all(oidc):
        errors.append("Staff OIDC requires STAFF_OIDC_ISSUER, STAFF_OIDC_AUDIENCE and STAFF_OIDC_JWKS_URL.")
    for name in ('staff_oidc_issuer', 'staff_oidc_jwks_url'):
        if (value := getattr(s, name)) and not value.startswith('https://'):
            errors.append(f'{name.upper()} must use HTTPS.')
    from app.agent.registry import BY_ID
    if set(s.agent_role_models) - (BY_ID.keys() | {'triage'}):
        errors.append('AGENT_ROLE_MODELS contains an unknown agent role.')
    if s.smtp_host and (not s.smtp_starttls or not s.smtp_from):
        errors.append('SMTP delivery requires SMTP_STARTTLS=true and SMTP_FROM.')
    if url := getattr(s, "twilio_status_callback_url", None):
        if not url.startswith("https://") or "_" in (urlsplit(url).hostname or ""):
            errors.append("TWILIO_STATUS_CALLBACK_URL must be a public https:// URL (Twilio allows no underscores "
                          "in its hostname).")
        if not getattr(s, "twilio_auth_token", None):
            errors.append("TWILIO_STATUS_CALLBACK_URL needs TWILIO_AUTH_TOKEN to verify Twilio's signatures.")
    errors += ehr_errors(s) + phone_errors(s) + transfer_errors(s) + outbound_errors(s)
    if url := s.twilio_inbound_callback_url:
        from app.workflows.sms_consent import PHONE
        try:
            parsed = urlsplit(url)
            valid = parsed.scheme == 'https' and parsed.hostname and '_' not in parsed.hostname and not (
                parsed.username or parsed.password or parsed.fragment)
        except ValueError:
            valid = False
        if not valid:
            errors.append('TWILIO_INBOUND_CALLBACK_URL must be a public HTTPS URL without userinfo or a fragment.')
        if not (s.twilio_auth_token and s.twilio_auth_token.get_secret_value()) or not re.fullmatch(r'AC[0-9a-fA-F]{32}', s.twilio_account_sid or '') or not PHONE.fullmatch(s.twilio_from or ''):
            errors.append('TWILIO_INBOUND_CALLBACK_URL requires TWILIO_AUTH_TOKEN, TWILIO_ACCOUNT_SID and an international TWILIO_FROM number.')
    if s.automation_enabled and (not s.workflow_enabled or not s.clinic_timezone):
        errors.append('AUTOMATION_ENABLED requires WORKFLOW_ENABLED and CLINIC_TIMEZONE.')
    if s.staff_alerts_enabled and (not s.automation_enabled or not s.staff_alert_recipient.strip()):
        errors.append('STAFF_ALERTS_ENABLED requires AUTOMATION_ENABLED and STAFF_ALERT_RECIPIENT.')
    if s.staff_alerts_enabled and getattr(s, 'staff_alert_connector', 'sandbox.message') not in STAFF_ALERT_BUILTINS \
            and not getattr(s, 'integration_plugin_modules', None):
        errors.append('STAFF_ALERT_CONNECTOR must be sandbox.message, twilio.sms or smtp.email, or a connector from a '
                      'package named in INTEGRATION_PLUGIN_MODULES.')
    if s.deployment_mode == "production" and demo_mode(s):
        errors.append("AGENT_MODEL=demo gives scripted replies without an AI model; it is refused in production.")
    if s.deployment_mode == "production":
        if s.debug:
            errors.append("DEBUG must be false in production.")
        if not s.clinic_timezone:
            errors.append("CLINIC_TIMEZONE is required in production.")
        errors.extend(f"{name} is required in production." for name in missing_llm_keys(s))
        for name in ("rate_limit_messages_per_minute", "rate_limit_sessions_per_minute",
                     "rate_limit_voice_per_minute", "rate_limit_tts_per_minute"):
            if getattr(s, name) <= 0:
                errors.append(f"{name.upper()} must be enabled in production.")
        if s.ehr_backend == "fhir":
            if not (s.fhir_base_url or "").startswith("https://"):
                errors.append("FHIR_BASE_URL must use HTTPS in production.")
            if not all((s.fhir_client_id, s.fhir_private_key_path, s.fhir_key_id)):
                errors.append("SMART Backend Services credentials are required in production FHIR mode.")
            if ".example/" in s.fhir_appointment_id_system:
                errors.append("Set FHIR_APPOINTMENT_ID_SYSTEM to a URI controlled by your clinic in production.")
    return errors


def phone_errors(s: Settings) -> list[str]:
    """Phone calls need the voice stack, and a room prefix the dispatch rule actually uses."""
    if not getattr(s, "phone_calls_enabled", False):
        return []
    errors = [f"PHONE_CALLS_ENABLED needs {name}." for name in s.missing_voice_settings()]
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", s.phone_room_prefix or ""):
        errors.append("PHONE_ROOM_PREFIX must be 1-32 letters, digits, '-' or '_' (the dispatch rule's room prefix).")
    return errors


def outbound_errors(s: Settings) -> list[str]:
    trunk = getattr(s, "phone_outbound_trunk_id", None)
    if not trunk:
        return []
    errors = [] if getattr(s, "phone_calls_enabled", False) else ["PHONE_OUTBOUND_TRUNK_ID needs PHONE_CALLS_ENABLED=true."]
    if not re.fullmatch(r"ST_[A-Za-z0-9]{6,64}", trunk):
        errors.append("PHONE_OUTBOUND_TRUNK_ID must be a LiveKit outbound trunk ID (ST_...).")
    if "outbound-".startswith(getattr(s, "phone_room_prefix", "call-") or "call-"):
        errors.append("PHONE_ROOM_PREFIX must not be a prefix of 'outbound-', the outbound call rooms.")
    if not 10 <= getattr(s, "phone_outbound_ringing_seconds", 30) <= 120:
        errors.append("PHONE_OUTBOUND_RINGING_SECONDS must be between 10 and 120.")
    return errors


def transfer_errors(s: Settings) -> list[str]:
    target = getattr(s, "phone_transfer_to", None)
    if not target:
        return []
    errors = [] if getattr(s, "phone_calls_enabled", False) else ["PHONE_TRANSFER_TO needs PHONE_CALLS_ENABLED=true."]
    if not re.fullmatch(r"tel:\+[1-9]\d{6,14}|sip:[^\s@]+@[A-Za-z0-9.-]+(:\d+)?", target):
        errors.append("PHONE_TRANSFER_TO must be tel:+<E.164 number> or sip:<user>@<host>.")
    if not 5 <= getattr(s, "phone_transfer_ringing_seconds", 30) <= 120:
        errors.append("PHONE_TRANSFER_RINGING_SECONDS must be between 5 and 120.")
    return errors


def ehr_errors(s: Settings) -> list[str]:
    """EHR_BACKEND=fhir needs a base URL, and SMART Backend Services needs all three of its settings."""
    backend = getattr(s, "ehr_backend", "sqlite")
    if backend not in ("sqlite", "fhir"):
        return [f"EHR_BACKEND must be sqlite or fhir (got {backend})."]
    business = getattr(s, "business_profile", "clinic")
    if business not in profiles():
        return [f"BUSINESS_PROFILE must be one of {', '.join(sorted(profiles()))} (got {business})."]
    if business != "clinic" and backend != "sqlite":
        return [f"BUSINESS_PROFILE={business} runs on the built-in SQLite store; set EHR_BACKEND=sqlite."]
    if backend == "sqlite":
        return []
    errors = []
    try:
        url = urlsplit(s.fhir_base_url or "")
        valid_base = url.scheme in ("http", "https") and bool(url.hostname) and not (
            url.username or url.password or url.query or url.fragment)
    except ValueError:
        valid_base = False
    if not valid_base:
        errors.append("EHR_BACKEND=fhir needs FHIR_BASE_URL (an http(s) URL).")
    try:
        valid_system = bool(urlsplit(s.fhir_appointment_id_system).scheme)
    except ValueError:
        valid_system = False
    if not valid_system:
        errors.append("FHIR_APPOINTMENT_ID_SYSTEM must be an absolute URI controlled by the clinic.")
    if getattr(s, "fhir_slot_management", "server") not in ("server", "client"):
        errors.append("FHIR_SLOT_MANAGEMENT must be server or client.")
    smart = {"FHIR_CLIENT_ID": s.fhir_client_id, "FHIR_PRIVATE_KEY_PATH": s.fhir_private_key_path,
             "FHIR_KEY_ID": s.fhir_key_id}
    if any(smart.values()) and not all(smart.values()):
        errors.append("SMART Backend Services needs all of " + ", ".join(smart) + ".")
    host = (s.fhir_base_url or "").split("/")[2:3]
    if s.fhir_client_id and (s.fhir_base_url or "").startswith("http://") and \
            not (host and host[0].split(":")[0] in ("localhost", "127.0.0.1")):
        errors.append("FHIR_BASE_URL must be https:// when SMART credentials are set (tokens and patient data).")
    if s.fhir_private_key_path and not os.path.isfile(s.fhir_private_key_path):
        errors.append("FHIR_PRIVATE_KEY_PATH doesn't name a readable file.")
    return errors


def missing_llm_keys(s: Settings) -> list[str]:
    """API key env var names the configured models need but that are unset."""
    providers = set()
    for spec in model_specs(s):
        try:
            providers.add(parse_spec(spec)[0])
        except ValueError:
            pass  # reported by config_errors
    keys = {"ANTHROPIC_API_KEY": s.anthropic_api_key, "OPENAI_API_KEY": s.openai_api_key}
    return sorted(name for p in providers if (name := _KEY_FOR_PROVIDER.get(p)) and not keys.get(name))


def demo_mode(s: Settings) -> bool:
    """A configured model is the rule-based demo stand-in (app.agent.llm.demo_model)."""
    return any(spec.strip().lower().split(":")[0] == "demo" for spec in model_specs(s))


def worker_count(env: dict[str, str] | None = None, argv: Sequence[str] | None = None) -> int:
    """Worker processes the server was asked for: --workers / -w on the command line (uvicorn,
    `fastapi run`, gunicorn; workers inherit the parent's argv) or WEB_CONCURRENCY."""
    env = os.environ if env is None else env
    argv = sys.argv if argv is None else argv
    counts = [env.get("WEB_CONCURRENCY", "1")]
    for i, arg in enumerate(argv):
        if arg in ("--workers", "-w") and i + 1 < len(argv):
            counts.append(argv[i + 1])
        elif arg.startswith("--workers="):
            counts.append(arg.split("=", 1)[1])
    return max(int(c) if c.strip().isdigit() else 1 for c in counts)
