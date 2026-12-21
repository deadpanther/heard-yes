"""Bounded connectors to operator-configured services, never arbitrary URLs or executable plugins.

WorkflowService owns actor authorization and exact-revision approval. This boundary additionally
validates consent and payloads. HTTP mutations are attempted once. An uncertain result must be
reconciled by a reviewer; a stable SMTP Message-ID is not a guarantee of exactly-once delivery.
"""

import hashlib
import importlib
import re
import smtplib
import ssl
from collections.abc import Callable
from datetime import UTC, datetime
from email.message import EmailMessage
from urllib.parse import quote
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, ValidationError

from app.core.config import settings
from app.integrations.google_auth import CALENDAR_API, GoogleAuthError, GoogleTokenSource, auth_mode
from voice_connector_sdk import (
    RESERVED_CONNECTOR_IDS, CommunicationPayload, ConnectorFailure, ConnectorHandler, ConnectorManifest, ConnectorReceipt,
    Registration, validate_receipt, validate_registration,
)


class ConnectorError(Exception):
    """A safe error. uncertain means a write may have happened; do not automatically resend."""

    def __init__(self, message: str, *, uncertain: bool = False):
        super().__init__(message)
        self.uncertain = uncertain


_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}\Z")
_PHONE = re.compile(r"\+[1-9][0-9]{7,14}\Z")
_EMAIL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}\Z")
_SID = re.compile(r"AC[0-9a-fA-F]{32}\Z")
_PROVIDERS = (
    ("sandbox.message", "Sandbox message", "Records a simulated notification. Nothing is sent externally.",
     ["message.preview"], ["message_content"], True),
    ("smtp.email", "SMTP email", "Sends one approved email through a configured STARTTLS server.",
     ["message.send"], ["email_address", "message_content"], False),
    ("twilio.sms", "Twilio SMS", "Submits one approved SMS. Provider acceptance is not delivery confirmation.",
     ["message.send"], ["phone_number", "message_content"], False),
    ("google.calendar", "Google Calendar", "Mirrors an approved appointment into the configured calendar without guest invitations.",
     ["calendar.write"], ["appointment_time", "appointment_reference"], False),
    ("microsoft.calendar", "Microsoft Calendar", "Mirrors an approved appointment into the configured account without guest invitations.",
     ["calendar.write"], ["appointment_time", "appointment_reference"], False),
    ("phone.call", "Phone call (AI voice)", "Places one approved call through the configured LiveKit outbound trunk. "
     "The assistant verifies the patient before saying why it called; an unanswered call leaves no message.",
     ["call.place"], ["phone_number", "call_purpose"], False),
    ("clinical.erx", "Clinical e-prescribing", "Unavailable: requires a reviewed provider adapter and enrolled prescriber workflow.",
     ["clinical.prescription.transmit"], ["clinical_order"], False),
    ("mcp.unreviewed", "Unreviewed MCP tools", "Unavailable: arbitrary servers and executable tools cannot be installed through chat.",
     [], [], False),
)

if not {provider[0] for provider in _PROVIDERS} <= RESERVED_CONNECTOR_IDS:
    raise RuntimeError("Update the public connector SDK reserved IDs when adding a built-in connector.")


def _secret(value) -> str:
    if hasattr(value, "get_secret_value"):
        value = value.get_secret_value()
    return value if isinstance(value, str) else ""


def _safe_id(value) -> str | None:
    return value if isinstance(value, str) and 0 < len(value) <= 512 and not any(ord(c) < 32 for c in value) else None


def _receipt(provider: str, external_id: str, status: str, summary: str) -> dict:
    return {"provider": provider, "external_id": external_id, "status": status, "summary": summary}


class IntegrationHub:
    def __init__(self, config=settings, http: httpx.Client | None = None,
                 connector_policy: Callable[[], frozenset[str]] | None = None):
        self.config = config
        self._connector_policy = connector_policy
        self._extensions: dict[str, Registration] = {}
        self._owned_http = http is None
        self.http = http if http is not None else httpx.Client(follow_redirects=False, trust_env=False)
        self._google_tokens = GoogleTokenSource.from_config(config, self.http)  # no network until a dispatch
        modules = getattr(config, "integration_plugin_modules", [])
        try:
            load_reviewed_plugins(self, modules)
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        if self._owned_http:
            self.http.close()

    def _value(self, name: str, default=None):
        return getattr(self.config, name, default)

    def _configured(self, connector_id: str) -> bool:
        if connector_id == "sandbox.message":
            return True
        if connector_id == "smtp.email":
            return bool(self._value("smtp_host") and self._value("smtp_from") and self._value("smtp_starttls", True))
        if connector_id == "twilio.sms":
            return bool(self._value("twilio_account_sid") and _secret(self._value("twilio_auth_token"))
                        and self._value("twilio_from"))
        if connector_id == "google.calendar":
            return bool(self._value("google_calendar_id")) and auth_mode(self.config) in ("refresh", "static")
        if connector_id == "microsoft.calendar":
            return bool(_secret(self._value("microsoft_calendar_access_token")))
        if connector_id == "phone.call":
            from app.voice import outbound
            return outbound.ready()
        return False

    def register(self, manifest: ConnectorManifest, handler: ConnectorHandler,
                 input_model: type[BaseModel], *, configured: bool = False) -> None:
        """Register trusted application code; no imports, URLs, or code are accepted from users.

        Implements voice_connector_sdk.ConnectorRegistry. The public contract (API version, reserved
        namespaces, strict input) raises ContractError, a ValueError. A fresh plugin is unavailable
        until its owner explicitly declares runtime prerequisites satisfied. The caller's
        WorkflowService still owns actor and approval policy.
        """
        manifest = validate_registration(manifest, handler, input_model)
        if manifest.id in {row[0] for row in _PROVIDERS} or manifest.id in self._extensions:
            raise ValueError("Connector IDs cannot shadow builtins or reserved clinical/MCP capabilities.")
        self._extensions[manifest.id] = Registration(manifest, handler, input_model, configured is True)

    def staff_alert_problem(self, connector_id: str, recipient: str) -> str | None:
        """Why this connector cannot carry staff queue alerts, or None. Checked once at startup, without network.

        Alerts go through a built-in message connector or a reviewed plugin whose input accepts the alert
        envelope. Calendar mirrors, calls and the reserved clinical and MCP IDs are not alert channels.
        """
        if connector_id in ("sandbox.message", "twilio.sms", "smtp.email"):
            return None
        extension = self._extensions.get(connector_id)
        if extension is None:
            return ("STAFF_ALERT_CONNECTOR must be sandbox.message, twilio.sms or smtp.email, or a connector "
                    "registered by a package in INTEGRATION_PLUGIN_MODULES.")
        if not extension.configured:
            return "STAFF_ALERT_CONNECTOR names a reviewed connector whose own settings are missing or invalid."
        try:
            extension.input_model.model_validate({"connector_id": connector_id, "recipient": recipient, "consent": True,
                                                  "subject": "Clinic callback queue alert", "body": "Alert check"})
        except ValidationError:
            return "STAFF_ALERT_RECIPIENT is not a recipient that the STAFF_ALERT_CONNECTOR connector accepts."
        return None

    def catalog(self) -> list[dict]:
        destinations = {"sandbox.message": [], "smtp.email": ["operator-configured STARTTLS SMTP server"],
                        "twilio.sms": ["https://api.twilio.com"],
                        "google.calendar": ["https://www.googleapis.com", "https://oauth2.googleapis.com"],
                        "microsoft.calendar": ["https://graph.microsoft.com"], "clinical.erx": [], "mcp.unreviewed": [],
                        "phone.call": ["operator-configured LiveKit outbound SIP trunk"]}
        rows = [{"id": cid, "name": name, "description": description, "operations": operations,
                 "configured": self._configured(cid), "sandbox": sandbox, "license": "MIT",
                 "permissions": operations, "data_categories": data, "destinations": destinations[cid],
                 "retry_policy": "never", "idempotency": "provider_key" if "calendar" in cid else "workflow_only"}
                for cid, name, description, operations, data, sandbox in _PROVIDERS]
        for registered in self._extensions.values():
            rows.append({**registered.manifest.model_dump(mode="json"), "configured": registered.configured,
                         "input_schema": registered.input_model.model_json_schema(),
                         "output_schema": ConnectorReceipt.model_json_schema()})
        if self._connector_policy is not None:
            blocked = self._blocked()
            for row in rows:
                row['server_configured'] = row['configured']
                row['workspace_enabled'] = row['id'] not in blocked
                row['configured'] = row['server_configured'] and row['workspace_enabled']
        return rows

    def _blocked(self) -> frozenset[str]:
        if self._connector_policy is None:
            return frozenset()
        try:
            return self._connector_policy()
        except Exception:
            raise ConnectorError('Workspace connection settings are unavailable. No external action was attempted.') from None

    def dispatch(self, connector_id: str, payload: dict, idempotency_key: str, **call) -> dict:
        """call: for phone.call only, the task's patient_id and task_id (the agent verifies that patient)."""
        if not isinstance(idempotency_key, str) or not _KEY.fullmatch(idempotency_key):
            raise ConnectorError("A bounded, non-secret workflow idempotency key is required.")
        if connector_id in self._blocked():
            raise ConnectorError('This connection is turned off for the workspace. No external action was attempted.')
        if connector_id in self._extensions:
            return self._extension(connector_id, payload, idempotency_key)
        if not self._configured(connector_id):
            raise ConnectorError("That connector is unavailable or not configured. No external action was attempted.")
        try:
            message = CommunicationPayload.model_validate(payload)
        except ValidationError:
            raise ConnectorError("The approved communication payload is invalid. Review its fields.") from None
        if message.connector_id != connector_id:
            raise ConnectorError("The selected connector does not match the approved payload.")
        key = hashlib.sha256(idempotency_key.encode()).hexdigest()
        if connector_id == "sandbox.message":
            return _receipt("sandbox", f"sandbox-{key[:24]}", "sandboxed",
                            "Sandbox notification recorded. No external message was sent.")
        if not message.consent:
            raise ConnectorError("Recorded recipient consent is required before an external communication.")
        if connector_id == "smtp.email":
            return self._email(message, key)
        if connector_id == "twilio.sms":
            return self._sms(message)
        if connector_id == "google.calendar":
            return self._google(message, key)
        if connector_id == "microsoft.calendar":
            return self._microsoft(message, idempotency_key)
        if connector_id == "phone.call":
            return self._call(message, key, **call)
        raise ConnectorError("That connector is unavailable.")

    def _call(self, message: CommunicationPayload, key: str, patient_id: str | None = None,
              task_id: str | None = None) -> dict:
        if not patient_id or not task_id:
            raise ConnectorError("A call needs a patient record so the assistant can verify who answers.")
        if not _PHONE.fullmatch(message.recipient):
            raise ConnectorError("A call needs an E.164 phone number (+15550100101).")
        from app.voice import outbound
        outbound.place_call(message.recipient, message.body, patient_id, task_id, key)
        return _receipt("livekit", f"call-{key[:24]}", "accepted",
                        "The call is being placed. This does not confirm it was answered; see the task history.")

    def _extension(self, connector_id: str, payload: dict, idempotency_key: str) -> dict:
        extension = self._extensions[connector_id]
        if not extension.configured:
            raise ConnectorError("That reviewed connector has not been configured. No external action was attempted.")
        try:
            parsed = extension.input_model.model_validate(payload)
        except ValidationError:
            raise ConnectorError("The reviewed connector input does not match its declared schema.") from None
        if "connector_id" in type(parsed).model_fields and getattr(parsed, "connector_id") != connector_id:
            raise ConnectorError("The selected connector does not match the approved payload.")
        if not extension.manifest.sandbox and payload.get("consent") is not True:
            raise ConnectorError("Recorded consent is required before an external connector action.")
        try:
            receipt = validate_receipt(extension.manifest,
                                       extension.handler(parsed.model_dump(mode="json"), idempotency_key))
        except ConnectorError:
            raise
        except ConnectorFailure as failure:
            if failure.uncertain is False:
                # The plugin's own claim that nothing was sent. Its text is not shown or logged.
                raise ConnectorError("The reviewed connector reports that the action was refused. "
                                     "No external action is confirmed.") from None
            raise ConnectorError("The reviewed connector failed or returned an invalid receipt. Review the task.",
                                 uncertain=not extension.manifest.sandbox) from None
        except Exception:
            raise ConnectorError("The reviewed connector failed or returned an invalid receipt. Review the task.",
                                 uncertain=not extension.manifest.sandbox) from None
        return receipt.model_dump(mode="json")

    def _timeout(self) -> float:
        value = self._value("integration_timeout_seconds", 10)
        if not isinstance(value, (float, int)) or isinstance(value, bool) or not 0 < value <= 120:
            raise ConnectorError("Integration timeout configuration is invalid.")
        return float(value)

    def _request(self, method: str, url: str, **kwargs) -> httpx.Response:
        try:
            response = self.http.request(method, url, timeout=self._timeout(), follow_redirects=False, **kwargs)
        except httpx.RequestError as error:
            before_send = isinstance(error, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout))
            raise ConnectorError("The provider connection failed. Review the task before retrying.",
                                 uncertain=method != "GET" and not before_send) from None
        except (ValueError, TypeError):
            raise ConnectorError("The provider request configuration is invalid.") from None
        if response.status_code >= 300:
            uncertain = method != "GET" and (response.status_code >= 500 or response.status_code == 408
                                               or response.status_code < 400)
            raise ConnectorError(f"The provider returned HTTP {response.status_code}. No delivery is confirmed.",
                                 uncertain=uncertain)
        return response

    @staticmethod
    def _json(response: httpx.Response) -> dict:
        try:
            body = response.json()
        except ValueError:
            raise ConnectorError("The provider returned an unreadable result. Staff must reconcile it.", uncertain=True) from None
        if not isinstance(body, dict):
            raise ConnectorError("The provider returned an invalid result. Staff must reconcile it.", uncertain=True)
        return body

    def _sms(self, message: CommunicationPayload) -> dict:
        account, sender = self._value("twilio_account_sid"), self._value("twilio_from")
        if not isinstance(account, str) or not _SID.fullmatch(account) or not isinstance(sender, str) \
                or not _PHONE.fullmatch(sender) or not _PHONE.fullmatch(message.recipient):
            raise ConnectorError("SMS account and E.164 phone number configuration must be reviewed.")
        response = self._request("POST", f"https://api.twilio.com/2010-04-01/Accounts/{account}/Messages.json",
                                 auth=httpx.BasicAuth(account, _secret(self._value("twilio_auth_token"))),
                                 data={"To": message.recipient, "From": sender, "Body": message.body,
                                       **({"StatusCallback": callback} if (callback := self._value(
                                           "twilio_status_callback_url")) else {})})
        body = self._json(response)
        external_id, state = _safe_id(body.get("sid")), body.get("status")
        if state in ("failed", "undelivered", "canceled"):
            raise ConnectorError("The SMS provider reports the message failed. No delivery is confirmed.")
        if external_id is None or state not in ("accepted", "queued", "sending", "sent", "delivered"):
            raise ConnectorError("The SMS provider result is incomplete. Staff must reconcile it.", uncertain=True)
        if state == "delivered":
            return _receipt("twilio", external_id, "delivered", "The SMS provider reports delivery.")
        return _receipt("twilio", external_id, "accepted", "The SMS provider accepted the request; delivery is not confirmed.")

    def _email(self, message: CommunicationPayload, key: str) -> dict:
        sender = self._value("smtp_from")
        host, port = self._value("smtp_host"), self._value("smtp_port", 587)
        username, password = self._value("smtp_username"), _secret(self._value("smtp_password"))
        if not isinstance(sender, str) or not _EMAIL.fullmatch(sender) or not _EMAIL.fullmatch(message.recipient):
            raise ConnectorError("A single valid sender and recipient email address are required.")
        if not isinstance(host, str) or not host or any(c.isspace() or ord(c) < 32 for c in host) \
                or not isinstance(port, int) or isinstance(port, bool) or not 0 < port <= 65535:
            raise ConnectorError("The email server configuration is invalid.")
        if not self._value("smtp_starttls", True) or bool(username) != bool(password):
            raise ConnectorError("Email requires STARTTLS and a complete authentication configuration when used.")
        email = EmailMessage()
        try:
            email["From"], email["To"], email["Subject"] = sender, message.recipient, message.subject
            email["Message-ID"] = f"<{key}@voice-agent.invalid>"
            email.set_content(message.body)
        except ValueError:
            raise ConnectorError("Email headers are invalid. Review the approved message.") from None
        server, sending = None, False
        try:
            server = smtplib.SMTP(host, port, timeout=self._timeout())
            server.ehlo()
            server.starttls(context=ssl.create_default_context())
            server.ehlo()
            if username:
                server.login(username, password)
            sending = True
            refused = server.send_message(email, from_addr=sender, to_addrs=[message.recipient])
            if refused:
                raise ConnectorError("The email server refused the recipient. No delivery is confirmed.")
        except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused, smtplib.SMTPDataError,
                smtplib.SMTPAuthenticationError, smtplib.SMTPNotSupportedError):
            raise ConnectorError("The email server refused the request. No delivery is confirmed.") from None
        except (smtplib.SMTPException, OSError):
            raise ConnectorError("The email connection failed. Staff must review the result before retrying.",
                                 uncertain=sending) from None
        finally:
            if server is not None:
                try:
                    server.quit()
                except (smtplib.SMTPException, OSError):
                    try:
                        server.close()
                    except (smtplib.SMTPException, OSError):
                        pass
        return _receipt("smtp", f"<{key}@voice-agent.invalid>", "accepted",
                        "The email server accepted the message; recipient delivery is not confirmed.")

    @staticmethod
    def _calendar_times(message: CommunicationPayload) -> tuple[datetime, datetime]:
        try:
            start, end = datetime.fromisoformat(message.start_time or ""), datetime.fromisoformat(message.end_time or "")
            if message.timezone:
                ZoneInfo(message.timezone)
            if start.tzinfo is None or end.tzinfo is None or start >= end or not message.appointment_id:
                raise ValueError
        except (ValueError, KeyError):
            raise ConnectorError("Calendar mirroring requires an appointment reference and ordered times with UTC offsets.") from None
        return start, end

    def _google(self, message: CommunicationPayload, key: str) -> dict:
        calendar = self._value("google_calendar_id")
        if message.recipient not in ("configured-calendar", calendar):
            raise ConnectorError("This connector mirrors only to the configured calendar, without guest invitations.")
        start, end = self._calendar_times(message)
        url = f"{CALENDAR_API}/calendars/{quote(calendar, safe='')}/events"
        event = {"id": key, "summary": "Clinic appointment", "visibility": "private",
                 "start": {"dateTime": start.isoformat()}, "end": {"dateTime": end.isoformat()},
                 "extendedProperties": {"private": {"workflowKey": key, "appointmentReference": message.appointment_id}}}
        token = self._google_access_token()
        headers = {"Authorization": "Bearer " + token}
        try:
            response = self.http.request("POST", url, params={"sendUpdates": "none"}, json=event, headers=headers,
                                         timeout=self._timeout(), follow_redirects=False)
        except httpx.RequestError as error:
            before_send = isinstance(error, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout))
            raise ConnectorError("The calendar connection failed. Staff must review the result before retrying.",
                                 uncertain=not before_send) from None
        except (ValueError, TypeError):
            raise ConnectorError("The calendar connection configuration is invalid.") from None
        if response.status_code == 409:
            # A deterministic Google event ID makes a duplicate create reconcilable without sending again.
            try:
                response = self._request("GET", f"{url}/{key}", headers=headers)
            except ConnectorError:
                raise ConnectorError("The existing calendar event could not be verified. Staff must reconcile it.", uncertain=True) from None
        elif response.status_code >= 300:
            if response.status_code == 401 and self._google_tokens is not None:
                # The write is not replayed; the next staff-approved attempt fetches a fresh token.
                self._google_tokens.invalidate(token)
            raise ConnectorError(f"The calendar provider returned HTTP {response.status_code}. No mirror is confirmed.",
                                 uncertain=response.status_code >= 500 or response.status_code < 400 or response.status_code == 408)
        body = self._json(response)
        try:
            same = (body.get("id") == key and body.get("summary") == event["summary"]
                    and body.get("status") != "cancelled" and not body.get("attendees")
                    and body.get("extendedProperties", {}).get("private", {}).get("workflowKey") == key
                    and body.get("extendedProperties", {}).get("private", {}).get("appointmentReference") == message.appointment_id
                    and datetime.fromisoformat(body["start"]["dateTime"]) == start
                    and datetime.fromisoformat(body["end"]["dateTime"]) == end)
        except (KeyError, TypeError, ValueError):
            same = False
        if not same:
            raise ConnectorError("The calendar event does not match the approved mirror. Staff must reconcile it.", uncertain=True)
        return _receipt("google.calendar", key, "accepted", "The configured calendar accepted the appointment mirror; no guest invitations were sent.")

    def _google_access_token(self) -> str:
        """Refresh credentials when configured, else the operator's static token (unchanged behavior)."""
        if self._google_tokens is None:
            return _secret(self._value("google_calendar_access_token"))
        try:
            return self._google_tokens.access_token(self._timeout())
        except GoogleAuthError as error:
            raise ConnectorError(str(error)) from None

    def _microsoft(self, message: CommunicationPayload, idempotency_key: str) -> dict:
        if message.recipient != "configured-calendar":
            raise ConnectorError("This connector mirrors only to the configured calendar, without guest invitations.")
        start, end = self._calendar_times(message)
        transaction_id = str(uuid5(NAMESPACE_URL, "voice-agent:" + idempotency_key))
        event = {"subject": "Clinic appointment", "sensitivity": "private", "showAs": "busy",
                 "transactionId": transaction_id,
                 "start": {"dateTime": start.astimezone(UTC).replace(tzinfo=None).isoformat(), "timeZone": "UTC"},
                 "end": {"dateTime": end.astimezone(UTC).replace(tzinfo=None).isoformat(), "timeZone": "UTC"}}
        response = self._request("POST", "https://graph.microsoft.com/v1.0/me/events", json=event,
                                 headers={"Authorization": "Bearer " + _secret(self._value("microsoft_calendar_access_token"))})
        body = self._json(response)
        external_id = _safe_id(body.get("id"))
        try:
            # Graph commonly returns seven fractional digits even when the request has none.
            actual_start = datetime.fromisoformat(body["start"]["dateTime"])
            actual_end = datetime.fromisoformat(body["end"]["dateTime"])
            actual_start = actual_start.replace(tzinfo=UTC) if actual_start.tzinfo is None else actual_start.astimezone(UTC)
            actual_end = actual_end.replace(tzinfo=UTC) if actual_end.tzinfo is None else actual_end.astimezone(UTC)
            matches = (body.get("subject") == event["subject"] and body.get("transactionId") == transaction_id
                       and body["start"]["timeZone"] == "UTC" and body["end"]["timeZone"] == "UTC"
                       and actual_start == start.astimezone(UTC) and actual_end == end.astimezone(UTC))
        except (KeyError, TypeError, ValueError):
            matches = False
        if external_id is None or body.get("isCancelled") is True or body.get("attendees") or not matches:
            raise ConnectorError("The calendar result could not be verified. Staff must reconcile it.", uncertain=True)
        return _receipt("microsoft.calendar", external_id, "accepted",
                        "The configured calendar accepted the appointment mirror; no guest invitations were sent.")


def load_reviewed_plugins(hub: IntegrationHub, module_names: list[str]) -> None:
    """Load operator-configured installed Python packages, never chat-provided code or URLs.

    Each trusted package exports register_integrations(hub). Python packages are not sandboxed;
    review them as application code before adding their module names to server configuration.
    """
    if not isinstance(module_names, (list, tuple)) or len(module_names) > 20:
        raise ValueError("Reviewed plugin configuration must be a bounded list of distinct installed modules.")
    if any(not isinstance(name, str) or len(name) > 150
           or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*", name) for name in module_names):
        raise ValueError("Reviewed plugin module names must be absolute Python module paths, not URLs or files.")
    if len(set(module_names)) != len(module_names):
        raise ValueError("Reviewed connector modules must be distinct.")
    for name in module_names:
        try:
            module = importlib.import_module(name)
            register = getattr(module, "register_integrations", None)
            if not callable(register):
                raise ValueError("Missing registration function")
            register(hub)
        except Exception:
            raise ValueError("An installed reviewed connector package failed to initialize. Check server configuration.") from None
