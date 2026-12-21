from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @field_validator('database_url', mode='before')
    @classmethod
    def empty_database_url(cls, value):
        # Compose can explicitly clear an inherited URL to select isolated SQLite storage.
        return None if value == '' else value

    app_name: str = "Heard Yes"
    debug: bool = False
    deployment_mode: Literal["development", "production"] = "development"
    database_path: str = "data/ehr.db"
    database_url: SecretStr | None = None  # optional Postgres app store; explicit SQLite EHR paths stay local
    medication_workbench_enabled: bool = False  # opt-in staff reconciliation; never prescribing
    max_verification_attempts: int = 2  # then code hands the caller to staff (possible new patient)
    hold_minutes: int = 5  # how long a slot is reserved while the caller confirms
    triage_timeout_seconds: float = 4.0  # stalled triage -> no result, route unchanged
    # "provider:model", e.g. "anthropic:claude-opus-5-5" or "openai:gpt-5"
    agent_model: str = "anthropic:claude-opus-5-5"
    supervisor_model: str | None = None  # per-agent overrides of agent_model
    scheduling_model: str | None = None
    triage_model: str | None = None  # intent/urgency classifier; small fast model recommended
    anthropic_api_key: SecretStr | None = None  # unset: SDKs fall back to their own env vars
    openai_api_key: SecretStr | None = None
    agent_effort: str = "low"  # low latency for voice; raise if reasoning suffers
    # OpenAI-only override, e.g. "none" (gpt-5.1+) or "minimal" (gpt-5) to turn reasoning off.
    openai_reasoning_effort: str | None = None

    # Conversation memory. Sessions are written through to SQLite every turn; these bound only
    # the in-memory cache (evicted sessions reload from the DB on their next message).
    session_cache_size: int = 500
    session_idle_ttl_seconds: int = 1800
    memory_retention_days: int = 365  # sessions, turns and patient memory older than this are deleted

    # Voice input. LiveKit = room + WebRTC transport only; Deepgram = streaming STT. Text chat needs neither.
    livekit_url: str | None = None  # ws://localhost:7880 (livekit-server --dev) or wss://<project>.livekit.cloud
    livekit_api_key: SecretStr | None = None
    livekit_api_secret: SecretStr | None = None
    # Which adapters the voice path uses: a built-in name, or "package.module:factory" for your own
    # (docs/voice-providers.md). Read at startup and per call; not changeable from the admin view.
    voice_stt_provider: str = "deepgram"
    voice_tts_provider: str = "cartesia"
    deepgram_api_key: SecretStr | None = None
    deepgram_model: str = "flux-general-en"  # Flux: streaming STT with built-in end-of-turn detection
    deepgram_eot_threshold: float | None = None  # 0.5-1.0; higher waits longer before ending a turn. None: 0.7
    deepgram_eot_timeout_ms: int | None = None  # 500-60000; ends a turn after this much silence. None: 5000
    voice_idle_timeout_seconds: float = 120  # close the voice room after this long without caller activity

    # Voice output: Cartesia TTS for assistant replies. Without it the browser speaks replies itself.
    cartesia_api_key: SecretStr | None = None
    cartesia_model: str = "sonic-3.6"
    cartesia_voice_id: str = "db6b0ed5-d5d3-463d-ae85-518a07d3c2b4"  # "Skylar", Cartesia's customer-care voice
    cartesia_version: str = "2026-08-14"  # Cartesia-Version API header
    tts_timeout_seconds: float = 15
    tts_sample_rate: int = 24000  # agent voice published into the LiveKit room (raw PCM)
    barge_in_min_words: int = 1  # caller words heard while the agent talks before it stops talking
    # After Deepgram ends the caller's turn, wait this long for more speech before answering
    # (0 = answer immediately); longer when the turn ends on "and", "so", "um"...
    turn_end_grace_ms: int = 800
    turn_end_grace_connector_ms: int = 1800

    # ---- Production infra (owner: infra; app.main, app.api) ----
    log_level: str = "INFO"  # level for our app.* loggers; libraries log WARNING and above
    # Token buckets per client IP and session (durable in production/Postgres; 0 disables).
    rate_limit_messages_per_minute: int = 30  # POST /chat/sessions/{id}/messages (LLM cost)
    rate_limit_tts_per_minute: int = 60  # POST .../tts (Cartesia cost); the UI calls it once per reply
    rate_limit_voice_per_minute: int = 10  # POST .../voice (LiveKit room + receiver)
    rate_limit_sessions_per_minute: int = 20  # POST /chat/sessions (per IP only)
    max_request_body_bytes: int = 65536  # larger bodies get 413; a max-length message is ~24 KB of JSON
    # LiveKit URL handed to the browser, when it differs from the backend's LIVEKIT_URL (containers:
    # backend ws://host.docker.internal:7880, browser ws://localhost:7880). Unset: LIVEKIT_URL.
    livekit_public_url: str | None = None
    # Staff queue (/staff/*: escalation tickets with patient details). One shared bearer token, at
    # least 32 characters (e.g. `openssl rand -hex 32`). Unset: the staff API is off (404).
    staff_api_token: SecretStr | None = None
    rate_limit_staff_per_minute: int = 20  # failed /staff/* token attempts per client IP; valid ones are free
    # ---- end production infra ----

    # ---- Clinic clock (owner: safety review) ----
    # IANA zone of the clinic, e.g. America/New_York. Doctor hours and appointment times are clinic
    # wall-clock times; unset: the server's local time is used (startup warns). Containers run in UTC.
    clinic_timezone: str | None = None
    # ---- end clinic clock ----

    # ---- Voice progress acknowledgement (owner: voice latency) ----
    # Voice only: when the reply needs a tool round (another model call), the agent says a short
    # "One moment." meanwhile, so the caller hears something sooner. False: only the reply is spoken.
    voice_filler: bool = True
    # Phone calls through LiveKit telephony (docs/runbook.md, "Phone calls"). Off by default: a public
    # number lets anyone start a call that spends speech and model credits.
    phone_calls_enabled: bool = False
    phone_room_prefix: str = "call-"  # the LiveKit dispatch rule's room prefix
    phone_max_concurrent_calls: int = 3  # further calls are hung up
    phone_max_call_seconds: float = 900  # a call is ended after this long
    # Live handoff: after a non-emergency escalation, transfer the call here (tel:+15550100 or sip:...).
    # Unset: the caller gets a ticket and a callback, as in the browser. The SIP trunk must allow REFER.
    phone_transfer_to: str | None = None
    phone_transfer_ringing_seconds: int = 30
    # Outbound calls (the `phone.call` connector): a LiveKit outbound SIP trunk. Unset: no call is ever
    # placed. Each call is a staff-approved communication with recorded consent, like a text.
    phone_outbound_trunk_id: str | None = None
    phone_outbound_ringing_seconds: int = 30
    # ---- end voice progress acknowledgement ----

    # ---- EHR integration (owner: EHR adapters; app.ehr) ----
    # All agent reads and writes use this adapter: "sqlite" (the seeded mock) or "fhir" (HL7 FHIR R4).
    # Use a separate DATABASE_PATH per EHR source. See docs/ehr-integration.md.
    ehr_backend: str = "sqlite"
    fhir_base_url: str | None = None  # e.g. https://fhir.example-ehr.com/api/FHIR/R4
    # SMART Backend Services. No client id: no auth at all (open test servers only, never with patient data).
    fhir_client_id: str | None = None
    fhir_private_key_path: str | None = None  # PEM, RSA (RS384) or P-384 EC (ES384); public key registered with the EHR
    fhir_key_id: str | None = None  # the `kid` of that key in the JWKS registered with the EHR
    fhir_scopes: str = ("system/Patient.rs system/Coverage.rs system/Practitioner.rs system/PractitionerRole.rs "
                        "system/Location.rs system/Schedule.rs system/Slot.rs system/Appointment.crus")
    fhir_timeout_seconds: float = 10
    # Appointment.identifier.system for the APT numbers callers hear: a URI the clinic controls.
    fhir_appointment_id_system: str = "https://heard-yes.example/fhir/sid/appointment-id"
    # Who keeps Slot.status in step with bookings. "server": the EHR does (vendor EHRs). "client": the
    # adapter claims a Slot (free -> busy with If-Match) before booking and frees it on cancel, for
    # generic FHIR stores such as HAPI that don't manage slots. See docs/ehr-integration.md.
    fhir_slot_management: str = "server"
    # ---- end EHR integration ----

    # Business profile (app.profiles): clinic, or salon (a demo of another business on the SQLite store).
    business_profile: str = "clinic"

    # Agent platform. Single-clinic by default; actor scopes also isolate workflow data.
    clinic_id: str = Field("default", min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    agent_role_models: dict[str, str] = Field(default_factory=dict)
    workflow_enabled: bool = True
    automation_enabled: bool = False
    automation_poll_seconds: int = Field(30, ge=1, le=300)
    # Waitlist matching (app.workflows.waitlist) runs inside automation, on its own slower interval: each
    # open entry reads the provider's free slots, which on FHIR is network calls.
    waitlist_sweep_seconds: int = Field(300, ge=30, le=86400)
    waitlist_offers_per_sweep: int = Field(50, ge=1, le=500)
    reminder_max_lateness_seconds: int = Field(3600, ge=1, le=86400)
    staff_alerts_enabled: bool = False
    # A built-in message connector, or one registered by a package in INTEGRATION_PLUGIN_MODULES.
    staff_alert_connector: str = Field('sandbox.message', pattern=r'^[a-z][a-z0-9_.-]{0,99}$')
    staff_alert_recipient: str = Field('', max_length=200)
    # Optional staff JWT authentication. Membership is enrolled locally, never inferred from claims.
    staff_oidc_issuer: str | None = None
    staff_oidc_audience: str | None = None
    staff_oidc_jwks_url: str | None = None
    # Reviewed connectors. Disabled until configured; credentials never enter agent context.
    integration_timeout_seconds: float = 10
    integration_plugin_modules: list[str] = Field(default_factory=list)
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from: str | None = None
    smtp_starttls: bool = True
    twilio_account_sid: str | None = None
    twilio_auth_token: SecretStr | None = None
    twilio_from: str | None = None
    google_calendar_id: str | None = None
    google_calendar_access_token: SecretStr | None = None  # static token; ignored when refresh fields are set
    # Operator-provisioned OAuth refresh credentials (docs/google-calendar-onboarding.md). All three or none.
    google_oauth_client_id: str | None = None
    google_oauth_client_secret: SecretStr | None = None
    google_oauth_refresh_token: SecretStr | None = None
    microsoft_calendar_access_token: SecretStr | None = None
    # Public HTTPS URL of POST /webhooks/twilio/status, as Twilio will call it (e.g.
    # https://clinic.example.com/webhooks/twilio/status). Set: each SMS asks Twilio for delivery
    # callbacks there, verified with TWILIO_AUTH_TOKEN. Unset: no callbacks, and the route is off (404).
    twilio_status_callback_url: str | None = None
    twilio_inbound_callback_url: str | None = None  # signed STOP/START callbacks; off until configured
    rate_limit_webhooks_per_minute: int = 300  # per client IP; signatures are checked on every call

    def missing_voice_settings(self) -> list[str]:
        """Env var names (never values) that voice needs but are unset; empty strings count as unset."""
        from app.voice import providers  # late: the providers read these settings

        required = {"LIVEKIT_URL": self.livekit_url, "LIVEKIT_API_KEY": self.livekit_api_key,
                    "LIVEKIT_API_SECRET": self.livekit_api_secret}
        return ([name for name, value in required.items() if not value]
                + providers.missing_settings(providers.speech_to_text, self))

    def missing_tts_settings(self) -> list[str]:
        """Env var names the selected speech output needs but are unset. Without speech output the
        browser speaks replies itself."""
        from app.voice import providers

        return providers.missing_settings(providers.text_to_speech, self)


settings = Settings()
