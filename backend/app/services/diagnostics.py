"""Read configuration and existing evidence only. Never probe a vendor on page fetch."""
from datetime import UTC, datetime

from app.agent.configuration import AgentConfigStore
from app.agent.llm.factory import parse_spec
from app.agent.provider_observations import model_fingerprint, provider_observations
from app.schemas.diagnostics import DiagnosticCheck, DiagnosticsView, ModelObservation
from app.workflows.models import Actor


def diagnostics(actor: Actor, store: AgentConfigStore, *, hub) -> DiagnosticsView:
    view = store.view(actor)  # also enforces current membership and business scope
    config = store.config
    checks = []
    current_models = {(provider, model_fingerprint(model))
        for item in view['effective_models'] for provider, model in [parse_spec(item['spec'])]}
    for provider, configured in view['providers'].items():
        selected = any(p == provider for p, _ in current_models)
        if provider == 'demo':
            status = 'scripted' if configured else 'disabled'
            action = 'Scripted replies only; no live AI model is tested.'
        elif configured:
            status = 'configured'
            action = 'Credentials present. Review recent outcomes; presence does not verify access or credit.'
        else:
            status = 'missing_settings'
            action = ('Ask your operator to configure this selected provider.' if selected else
                      'Not selected. Configure credentials before choosing this provider.')
        checks.append(DiagnosticCheck(id=provider, label=f'{provider.title()} model provider',
                                      status=status, action=action))
    checks.append(DiagnosticCheck(id='business_setup', label='Business and conversation setup',
        status='invalid' if view['validation_issues'] else 'configured',
        action='Review the guided business setup and save valid settings.' if view['validation_issues'] else
               'Saved settings pass local validation. This does not validate clinical safety.'))
    for id, label, configured in [('voice_input', 'LiveKit and speech input', not config.missing_voice_settings()),
                                  ('voice_output', 'Cartesia speech output', view['services']['voice_output'])]:
        checks.append(DiagnosticCheck(id=id, label=label, status='configured' if configured else 'missing_settings',
            action='Configuration present; voice availability has not been observed here.' if configured else
                   'Ask your operator to complete voice settings. Browser speech may use a different path.'))
    # Fixed connector IDs/names only. Do not echo manifests, destinations, account IDs or URLs.
    connector_labels = {'sandbox.message': 'Local message preview', 'smtp.email': 'Email', 'twilio.sms': 'SMS',
                        'google.calendar': 'Google Calendar mirror', 'microsoft.calendar': 'Microsoft Calendar mirror',
                        'phone.call': 'Outbound calls'}
    blocked = view['configuration']['blocked_connectors']
    for item in hub.catalog():
        if item['id'] not in connector_labels:
            continue
        enabled = item['id'] not in blocked
        configured = item.get('server_configured', item['configured'])
        checks.append(DiagnosticCheck(id=item['id'], label=connector_labels[item['id']],
            status='disabled' if not enabled else 'configured' if configured else 'missing_settings',
            action='Turned off in business setup.' if not enabled else
                   'Configuration only; no delivery, authorization or live availability was tested.' if configured else
                   'Ask your operator to complete connection setup. No external check was attempted.'))
    stored = provider_observations.persist
    observations = (provider_observations.saved(actor.clinic_id, store.db_path)
                    if stored else provider_observations.recent())
    evidence = ('Last 100 recorded model outcomes for this business. ' if stored else
                'Last 100 model outcomes in this worker only, lost on restart. ')
    return DiagnosticsView(scope='stored' if stored else 'process_local', checked_at=datetime.now(UTC).isoformat(), revision=view['revision'],
        process_started_at=provider_observations.started_at, checks=checks,
        observations=[ModelObservation(provider=o.provider, operation=o.operation, outcome=o.outcome,
            observed_at=o.observed_at, matches_current_model=(o.provider, o.model_fingerprint) in current_models)
            for o in observations],
        limitations=evidence + 'No observations means unknown. '
                     'A past success is not continuous availability. Configuration presence is not access, credit, '
                     'voice or delivery proof. No live checks run when this page loads.')
