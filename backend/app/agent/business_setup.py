"""Public business facts and reviewed setup choices; never deployment or clinical authority."""
import io
import json
import re
import zipfile
from urllib.parse import urlsplit
from uuid import uuid4
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.profile_ids import ProfileId
from app.profiles import profiles

USE_CASES = {
    'front_desk': ('General reception', 'Welcome visitors, answer public questions and guide them to the right next step.'),
    'appointments': ('Appointments & reservations', 'Help with available appointments and confirmed booking changes within this business’s booking scope.'),
    'information': ('Questions & public information', 'Focus on published services, location, contact information and frequently asked questions.'),
    'intake': ('Request intake', 'Collect a bounded request for staff review, without approving or completing staff decisions.'),
    'waitlist': ('Earlier openings', 'Collect requests for an earlier opening; an offer is not a confirmed booking.'),
    'staff_requests': ('Staff handoff', 'Help visitors describe what they need and record a request for staff assistance.'),
}
DOMAIN_LABELS = {'clinic': 'Healthcare', 'salon': 'Salon & wellness', 'restaurant': 'Restaurant',
                 'bar': 'Bar & events', 'school': 'School', 'university': 'University'}


class BusinessDetails(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)
    industry: str
    name: str = Field(min_length=1, max_length=120)
    use_case: str = 'front_desk'
    description: str = Field('', max_length=1500)
    website: str = Field('', max_length=512)
    phone: str = Field('', max_length=80)
    email: str = Field('', max_length=254)
    address: str = Field('', max_length=300)
    hours: str = Field('', max_length=400)
    knowledge: str = Field('', max_length=4000)
    services: tuple[str, ...] = Field(default=(), max_length=12)

    @field_validator('industry')
    @classmethod
    def installed_industry(cls, value):
        if value not in set(ProfileId):
            raise ValueError('Choose an installed business type.')
        return value

    @field_validator('use_case')
    @classmethod
    def supported_use_case(cls, value):
        if value not in USE_CASES:
            raise ValueError('Choose a supported use case.')
        return value

    @field_validator('services', mode='before')
    @classmethod
    def immutable_services(cls, value):
        return tuple(value) if isinstance(value, list) else value

    @field_validator('services')
    @classmethod
    def service_names(cls, value):
        if any(not item.strip() or len(item) > 80 or any(ord(c) < 32 for c in item) for item in value):
            raise ValueError('Service names must be short plain text.')
        return value

    @field_validator('name', 'description', 'phone', 'email', 'address', 'hours', 'knowledge')
    @classmethod
    def public_text(cls, value):
        if '<' in value or '>' in value or any(ord(c) < 32 and c not in '\n\t' for c in value):
            raise ValueError('Use plain public text.')
        return value.strip()

    @field_validator('name')
    @classmethod
    def named_business(cls, value):
        if not value:
            raise ValueError('Business name is required.')
        return value

    @field_validator('website')
    @classmethod
    def public_website(cls, value):
        value = value.strip()
        if any(ord(c) < 32 for c in value):
            raise ValueError('Use a public website URL.')
        if value:
            parsed = urlsplit(value)
            if parsed.scheme not in {'https', 'http'} or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
                raise ValueError('Use a public website URL without credentials or query parameters.')
        return value

    @field_validator('email')
    @classmethod
    def public_email(cls, value):
        if value and not re.fullmatch(r'[^\s@]{1,64}@[^\s@]{1,189}\.[^\s@.]{2,63}', value):
            raise ValueError('Enter a public contact email.')
        return value


def default_business(industry: str) -> BusinessDetails:
    profile = profiles()[industry]
    return BusinessDetails(industry=industry, name=profile.name)


def setup_choices(industry: str, workflows: bool) -> dict:
    from app.agent.prompts import greeting
    profile = profiles()[industry]
    cases = []
    for id, (label, description) in USE_CASES.items():
        enabled = id not in {'intake', 'waitlist'} or (workflows and id in profile.workflow_kinds)
        cases.append({'id': id, 'label': label, 'description': description, 'available': enabled})
    return {'domains': [{'id': p.id, 'label': DOMAIN_LABELS.get(p.id, p.id.title()), 'description': p.description,
                         'booking_scope': p.booking_notice or 'One verified appointment at a time; every change needs a read-back and later confirmation.'}
                        for p in profiles().values()],
            'use_cases': cases, 'business_defaults': default_business(industry).model_dump(mode='json'),
            'welcome_template': greeting(profile).replace(profile.name, '{business_name}', 1)}


CONNECTION_SETUP = {
    'sandbox.message': ('Local preview', (), 'Preview approved messages without sending anything externally.'),
    'smtp.email': ('Email', ('SMTP_HOST', 'SMTP_PORT', 'SMTP_USERNAME', 'SMTP_PASSWORD', 'SMTP_FROM', 'SMTP_STARTTLS'),
                   'Add a sending account and verified sender on the server. STARTTLS is required. Every message needs recorded consent and staff approval.'),
    'twilio.sms': ('Messaging', ('TWILIO_ACCOUNT_SID', 'TWILIO_AUTH_TOKEN', 'TWILIO_FROM'),
                   'Configure a Twilio sending number and account on the server. Consent, approvals and recipient opt-outs still apply.'),
    'google.calendar': ('Calendars', ('GOOGLE_CALENDAR_ID', 'GOOGLE_OAUTH_CLIENT_ID', 'GOOGLE_OAUTH_CLIENT_SECRET', 'GOOGLE_OAUTH_REFRESH_TOKEN'),
                        'Configure Calendar OAuth and a calendar on the server. This mirrors approved events; it does not supply booking availability.'),
    'microsoft.calendar': ('Calendars', ('MICROSOFT_CALENDAR_ACCESS_TOKEN',),
                           'Configure an authorized Microsoft Calendar account on the server. This mirrors approved events without guest invitations.'),
    'phone.call': ('Phone', ('PHONE_CALLS_ENABLED', 'PHONE_OUTBOUND_TRUNK_ID', 'LIVEKIT_URL', 'LIVEKIT_API_KEY', 'LIVEKIT_API_SECRET', 'DEEPGRAM_API_KEY', 'CARTESIA_API_KEY'),
                   'An outbound SIP trunk and voice services are required. Staff approve each consented call, and the caller is verified before its purpose is spoken.'),
    'clinical.erx': ('Unavailable', (), 'This app does not transmit prescriptions. A reviewed provider adapter and enrolled prescriber workflow are required.'),
    'mcp.unreviewed': ('Unavailable', (), 'Arbitrary MCP servers and unreviewed executable tools cannot be installed from this UI.'),
}


def connection_choices(catalog: list[dict], blocked: tuple[str, ...]) -> list[dict]:
    rows = []
    for item in catalog:
        category, fields, help_text = CONNECTION_SETUP.get(item['id'],
            ('Reviewed plugin', (), 'Installed plugins are trusted server code, managed by your operator. Permission declarations are for review; they are not a network or operating-system sandbox.'))
        rows.append({key: item.get(key) for key in ('id', 'name', 'description', 'sandbox', 'permissions', 'data_categories', 'destinations')} |
                    {'category': category, 'supported': category != 'Unavailable', 'setup_fields': list(fields),
                     'setup_help': help_text, 'server_configured': item.get('server_configured', item['configured']),
                     'workspace_enabled': item['id'] not in blocked})
    return rows


def deployment_bundle(industry: str, name: str, hostname: str, timezone: str, model: str) -> bytes:
    if industry not in profiles() or not re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}', hostname) or len(hostname) > 253:
        raise ValueError('Choose an installed type and a lowercase DNS hostname.')
    if not re.fullmatch(r'[a-z]+:[A-Za-z0-9][A-Za-z0-9._:/-]{0,119}', model):
        raise ValueError('The model identifier cannot be exported as environment configuration.')
    ZoneInfo(timezone)
    business = default_business(industry).model_copy(update={'name': name.strip()})
    business = BusinessDetails.model_validate(business.model_dump(mode='python'))
    if not business.name:
        raise ValueError('Business name is required.')
    id = industry + '-' + uuid4().hex[:8]
    manifest = {'businesses': [{'id': id, 'domain': hostname, 'profile': industry, 'timezone': timezone,
                               'backend_env': id+'.env', 'storage': 'sqlite'}]}
    environment = f'BUSINESS_PROFILE={industry}\nCLINIC_ID={id}\nCLINIC_TIMEZONE={timezone}\nEHR_BACKEND=sqlite\nAGENT_MODEL={model}\n'
    environment += '# Add this workspace’s own provider credentials. No credentials are copied from the current workspace.\nOPENAI_API_KEY=\nANTHROPIC_API_KEY=\n'
    instructions = ('This is a deployment plan, not an activated workspace. The existing workspace is unchanged.\n\n'
        f'1. Copy {id}.env.example to {id}.env and add separate provider/staff/voice credentials.\n'
        '2. Run the repository helper: python3 scripts/business_stack.py <this folder>/businesses.json --output <new empty output folder>.\n'
        '3. Review the generated gateway settings, DNS/TLS, access controls and private environment file before starting the stack.\n'
        '4. Enroll an admin in the new backend with app.workflows.cli. Open its /admin and import business.json, then review/save its setup.\n'
        'The starter uses synthetic booking records. Connect the appropriate record system before real use. Calendar connectors mirror approved events and are not booking sources.\n')
    result = io.BytesIO()
    with zipfile.ZipFile(result, 'w', zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr('businesses.json', json.dumps(manifest, indent=2))
        bundle.writestr('business.json', json.dumps({'version': 1, 'business': business.model_dump(mode='json')}, indent=2))
        bundle.writestr(id+'.env.example', environment)
        bundle.writestr('README.txt', instructions)
    return result.getvalue()
