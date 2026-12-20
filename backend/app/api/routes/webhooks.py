"""Provider callbacks. Each one is authenticated by the provider's signature over a URL we configured,
never by anything else in the request. Bodies hold phone numbers: nothing from them is logged."""

import logging
import re

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool

from app.api.rate_limit import rate_limit
from app.api.routes import chat
from app.api.routes.workflows import service
from app.core.config import settings
from app.voice import phone
from app.integrations.twilio_webhook import SETTINGS_HEADER, SIGNATURE_HEADER, valid_signature
from app.workflows.sms_consent import PHONE, SmsConsent, action_for

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/webhooks", tags=["webhooks"])

_MESSAGE_SID = re.compile(r"^(SM|MM)[0-9a-f]{32}$")
_ERROR_CODE = re.compile(r"^\d{1,6}$")


@router.post("/twilio/status", dependencies=[rate_limit("webhooks")])
async def twilio_status(request: Request) -> Response:
    """Twilio's message status callback. 200 with no body is what Twilio expects; an unknown or
    already-applied message gets the same answer, so the endpoint reveals nothing."""
    url, token = settings.twilio_status_callback_url, settings.twilio_auth_token
    if not url or not token or not token.get_secret_value():
        raise HTTPException(status_code=404, detail="Not Found")
    if "algorithm=" in request.headers.get(SETTINGS_HEADER, ""):
        logger.warning("Twilio callback signed with a webhook signing key; only Auth Token signatures are supported")
        raise HTTPException(status_code=403, detail="Signature not accepted.")
    form = await request.form()
    params = [(k, v) for k, v in form.multi_items() if isinstance(v, str)]
    if not valid_signature(token.get_secret_value(), url, params, request.headers.get(SIGNATURE_HEADER, "")):
        logger.warning("Twilio callback with an invalid signature refused")
        raise HTTPException(status_code=403, detail="Signature not accepted.")
    sid, status = form.get("MessageSid"), form.get("MessageStatus")
    if isinstance(sid, str) and _MESSAGE_SID.fullmatch(sid) and isinstance(status, str):
        code = form.get("ErrorCode")
        await run_in_threadpool(service(request).record_delivery, "twilio", sid, status,
                                code if isinstance(code, str) and _ERROR_CODE.fullmatch(code) else None)
    return Response(status_code=200)


@router.post('/twilio/inbound', dependencies=[rate_limit('webhooks')])
async def twilio_inbound(request: Request) -> Response:
    url, token = settings.twilio_inbound_callback_url, settings.twilio_auth_token
    if not url or not token or not token.get_secret_value():
        raise HTTPException(404, 'Not Found')
    if 'algorithm=' in request.headers.get(SETTINGS_HEADER, ''):
        raise HTTPException(403, 'Signature not accepted.')
    if request.headers.get('content-type', '').split(';')[0].strip().lower() != 'application/x-www-form-urlencoded':
        raise HTTPException(415, 'Form-encoded provider parameters are required.')
    form = await request.form()
    params = list(form.multi_items())
    if any(not isinstance(value, str) for _, value in params) or not valid_signature(
            token.get_secret_value(), url, params, request.headers.get(SIGNATURE_HEADER, '')):
        raise HTTPException(403, 'Signature not accepted.')
    for key in ('MessageSid', 'AccountSid', 'From', 'To'):
        if len(form.getlist(key)) != 1:
            raise HTTPException(422, 'Provider parameters are incomplete or ambiguous.')
    if any(len(form.getlist(key)) > 1 for key in ('OptOutType', 'Body')):
        raise HTTPException(422, 'Provider parameters are ambiguous.')
    sid, account, sender, recipient = (form[key] for key in ('MessageSid', 'AccountSid', 'From', 'To'))
    if account != settings.twilio_account_sid or recipient != settings.twilio_from:
        raise HTTPException(403, 'Provider scope not accepted.')
    if not _MESSAGE_SID.fullmatch(sid) or not PHONE.fullmatch(sender):
        raise HTTPException(422, 'Provider identifiers are invalid.')
    action = action_for(form.get('OptOutType'), form.get('Body', ''))
    if action:
        await run_in_threadpool(SmsConsent(service(request)).receive, sid, sender, action)
    return Response(content='<Response/>', media_type='application/xml')


@router.post("/livekit", dependencies=[rate_limit("webhooks")])
async def livekit_events(request: Request) -> Response:
    """LiveKit's room webhooks, used to answer phone calls (app.voice.phone). 200 for every verified
    event, handled or not, so LiveKit doesn't retry; nothing from the body is logged."""
    if not settings.phone_calls_enabled:
        raise HTTPException(status_code=404, detail="Not Found")
    body = await request.body()
    try:
        event = phone.verify(body, request.headers.get("authorization", ""))
    except Exception as e:  # bad signature, body hash, expiry or JSON
        logger.warning("LiveKit webhook refused: %s", type(e).__name__)
        raise HTTPException(status_code=403, detail="Signature not accepted.") from None
    await phone.handle(event, chat._sessions)
    return Response(status_code=200)
