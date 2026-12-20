"""Non-secret conversation settings, immutable session profiles and audited admin revisions."""
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_validator

from app.agent.llm.factory import PROVIDERS, model_override, parse_spec, spec_for_agent
from app.agent.registry import BY_ID
from app.core.config import Settings, settings
from app.db.backend import begin_write
from app.db.database import connect
from app.workflows.models import Actor, WorkflowError
from app.agent.business_setup import BusinessDetails, setup_choices


class FrozenModel(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True, allow_inf_nan=False)


def canonical_spec(value: str) -> str:
    provider, model = parse_spec(value)
    if len(value) > 128 or '://' in model or any(c.isspace() or ord(c) < 32 for c in model):
        raise ValueError('Invalid model identifier.')
    return f'{provider}:{model}'


class AgentTuning(FrozenModel):
    greeting: str | None = None
    agent_model: str
    cartesia_voice_id: str
    voice_idle_timeout_seconds: float
    voice_filler: bool
    turn_end_grace_ms: int
    turn_end_grace_connector_ms: int
    deepgram_eot_threshold: float | None
    deepgram_eot_timeout_ms: int | None
    workspace: BusinessDetails | None = None
    blocked_connectors: tuple[str, ...] = ()

    @field_validator('blocked_connectors', mode='before')
    @classmethod
    def immutable_connector_ids(cls, value):
        return tuple(value) if isinstance(value, list) else value

    @field_validator('blocked_connectors')
    @classmethod
    def bounded_connector_ids(cls, value):
        import re
        if len(value) > 64 or any(not re.fullmatch(r'[a-z][a-z0-9_.-]{0,99}', item) for item in value):
            raise ValueError('Use bounded connector identifiers.')
        return tuple(sorted(set(value)))

    @field_validator('agent_model')
    @classmethod
    def model_spec(cls, value: str) -> str:
        return canonical_spec(value)


class RoleModel(FrozenModel):
    role: str
    spec: str


class AgentProfile(FrozenModel):
    revision: int
    configuration: AgentTuning
    models: tuple[RoleModel, ...]


class SaveConfiguration(FrozenModel):
    base_revision: int
    configuration: AgentTuning


class RestoreConfiguration(FrozenModel):
    base_revision: int
    source_revision: int


def _roles() -> tuple[str, ...]:
    return (*BY_ID, 'triage')


def _profile(configuration: AgentTuning, revision: int, config: Settings) -> AgentProfile:
    return AgentProfile(revision=revision, configuration=configuration,
        models=tuple(RoleModel(role=role, spec=canonical_spec(spec_for_agent(role, config=config,
            default_model=configuration.agent_model))) for role in _roles()))


def environment_profile(config: Settings = settings) -> AgentProfile:
    values = {name: getattr(config, name) for name in AgentTuning.model_fields if hasattr(config, name)}
    return _profile(AgentTuning(greeting=None, **values), 0, config)


def _issues(value: AgentTuning, config: Settings = settings) -> list[str]:
    issues = []
    if value.workspace:
        if value.workspace.industry != config.business_profile:
            issues.append('workspace.industry (use a separate workspace for another business type)')
        cases = setup_choices(config.business_profile, config.workflow_enabled)['use_cases']
        if not any(c['id'] == value.workspace.use_case and c['available'] for c in cases):
            issues.append('workspace.use_case')
    if value.greeting is not None and (not value.greeting.strip() or len(value.greeting) > 600
            or any(ord(c) < 32 for c in value.greeting) or '<' in value.greeting or '>' in value.greeting):
        issues.append('greeting')
    try:
        UUID(value.cartesia_voice_id)
    except (ValueError, AttributeError):
        issues.append('cartesia_voice_id')
    for name, low, high in (('voice_idle_timeout_seconds', 0.1, 86400),
                           ('turn_end_grace_ms', 0, 60000), ('turn_end_grace_connector_ms', 0, 60000),
                           ('deepgram_eot_threshold', 0.5, 1), ('deepgram_eot_timeout_ms', 500, 60000)):
        number = getattr(value, name)
        if number is not None and not low <= number <= high:
            issues.append(name)
    return issues


def _provider_status(config: Settings) -> dict[str, bool]:
    status = {name: bool((key := getattr(config, name + '_api_key', None)) and key.get_secret_value().strip())
              for name in PROVIDERS}
    status['demo'] = config.deployment_mode == 'development'
    return status


class AgentConfigStore:
    def __init__(self, db_path: str | Path | None = None, *, config: Settings = settings):
        self.db_path, self.config = db_path, config

    def _admin(self, actor: Actor, conn) -> None:
        if actor.clinic_id != self.config.clinic_id:
            raise WorkflowError('Not Found', 404)
        if actor.role != 'admin' or actor.id == 'legacy-operator' or actor.id.startswith('automation:'):
            raise WorkflowError('Agent configuration requires a personal admin identity.', 403)
        member = conn.execute('SELECT role, active FROM workflow_staff WHERE clinic_id=? AND id=?',
                              (actor.clinic_id, actor.id)).fetchone()
        if not member or not member['active'] or member['role'] != 'admin':
            raise WorkflowError('An active admin identity is required.', 403)

    def _latest(self, conn):
        return conn.execute('SELECT revision, config, saved_by, saved_at FROM agent_config_revisions '
                            'WHERE clinic_id=? ORDER BY revision DESC LIMIT 1', (self.config.clinic_id,)).fetchone()

    def _current(self, conn) -> tuple[int, AgentTuning, object]:
        row = self._latest(conn)
        if row:
            return row['revision'], AgentTuning.model_validate_json(row['config']), row
        return 0, environment_profile(self.config).configuration, None

    def capture(self) -> AgentProfile:
        with closing(connect(self.db_path)) as conn:
            revision, tuning, _ = self._current(conn)
        profile = _profile(tuning, revision, self.config)
        if tuning.workspace and tuning.workspace.industry != self.config.business_profile:
            raise WorkflowError('Business setup does not match this workspace. Contact an administrator.', 503)
        if revision and any(not _provider_status(self.config)[parse_spec(model.spec)[0]] for model in profile.models):
            raise WorkflowError('The configured conversation model is unavailable. Contact an administrator.', 503)
        return profile

    def blocked_connectors(self) -> frozenset[str]:
        with closing(connect(self.db_path)) as conn:
            _, tuning, _ = self._current(conn)
        return frozenset(tuning.blocked_connectors)

    def view(self, actor: Actor) -> dict:
        with closing(connect(self.db_path)) as conn:
            self._admin(actor, conn)
            revision, tuning, row = self._current(conn)
            history = conn.execute('SELECT revision, saved_by, saved_at FROM agent_config_revisions '
                                   'WHERE clinic_id=? ORDER BY revision DESC LIMIT 8', (self.config.clinic_id,)).fetchall()
        profile = _profile(tuning, revision, self.config)
        return {'revision': revision, 'configuration': tuning.model_dump(mode='json'),
                'business_profile': self.config.business_profile,
                'updated_by': row['saved_by'] if row else None, 'updated_at': row['saved_at'] if row else None,
                'effective_models': [{'role': m.role, 'spec': m.spec,
                                      'inherited': not bool(model_override(m.role, config=self.config))}
                                     for m in profile.models],
                'providers': _provider_status(self.config),
                'services': {'voice_input': not self.config.missing_voice_settings(),
                             'voice_output': not self.config.missing_tts_settings()},
                'readonly': {name: getattr(self.config, name) for name in
                             ('deepgram_model', 'cartesia_model', 'agent_effort', 'openai_reasoning_effort')},
                'validation_issues': _issues(tuning, self.config),
                'history': [dict(item) for item in history],
                'applies_to': 'new_conversations'}

    def candidate(self, actor: Actor, *, base_revision: int, configuration: AgentTuning) -> AgentProfile:
        """Validate an unsaved candidate without requiring access to live providers."""
        with closing(connect(self.db_path)) as conn:
            self._admin(actor, conn)
            revision, _, _ = self._current(conn)
        if isinstance(base_revision, bool) or not isinstance(base_revision, int) or base_revision < 0:
            raise WorkflowError('A valid base revision is required.', 422)
        if revision != base_revision:
            raise WorkflowError('Configuration changed. Reload the latest revision before previewing.', 409)
        configuration = AgentTuning.model_validate(configuration.model_dump(mode='python'))
        if issues := _issues(configuration, self.config):
            raise WorkflowError('Invalid configuration fields: ' + ', '.join(issues) + '.', 422)
        if configuration.workspace is None:
            raise WorkflowError('Complete the guided business details before previewing.', 422)
        return _profile(configuration, revision, self.config)

    def history(self, actor: Actor, *, before_revision: int | None = None, limit: int = 20) -> dict:
        if not 1 <= limit <= 50 or (before_revision is not None and before_revision < 1):
            raise WorkflowError('Invalid history page.', 422)
        with closing(connect(self.db_path)) as conn:
            self._admin(actor, conn)
            cursor_clause = '' if before_revision is None else 'AND revision < ? '
            parameters = (self.config.clinic_id, limit + 1) if before_revision is None else (
                self.config.clinic_id, before_revision, limit + 1)
            rows = conn.execute('SELECT revision, saved_by, saved_at FROM agent_config_revisions '
                'WHERE clinic_id=? ' + cursor_clause + 'ORDER BY revision DESC LIMIT ?', parameters).fetchall()
        page = rows[:limit]
        return {'revisions': [dict(row) for row in page],
                'next_before_revision': page[-1]['revision'] if len(rows) > limit else None}

    def snapshot(self, actor: Actor, revision: int) -> dict:
        with closing(connect(self.db_path)) as conn:
            self._admin(actor, conn)
            row = conn.execute('SELECT revision, config, saved_by, saved_at FROM agent_config_revisions '
                'WHERE clinic_id=? AND revision=?', (self.config.clinic_id, revision)).fetchone()
        if not row:
            raise WorkflowError('Revision not found.', 404)
        return {'revision': row['revision'], 'saved_by': row['saved_by'], 'saved_at': row['saved_at'],
                'configuration': AgentTuning.model_validate_json(row['config']).model_dump(mode='json')}

    def restore(self, actor: Actor, *, base_revision: int, source_revision: int) -> dict:
        if isinstance(source_revision, bool) or not isinstance(source_revision, int) or source_revision < 1:
            raise WorkflowError('Select a saved revision to restore.', 422)
        snapshot = self.snapshot(actor, source_revision)
        return self.save(actor, base_revision=base_revision,
                         configuration=AgentTuning.model_validate(snapshot['configuration']))

    def save(self, actor: Actor, *, base_revision: int, configuration: AgentTuning) -> dict:
        # Revalidate even for programmatic callers that used model_construct/model_copy.
        provided = configuration.model_fields_set
        configuration = AgentTuning.model_validate(configuration.model_dump(mode='python'))
        if isinstance(base_revision, bool) or not isinstance(base_revision, int) or base_revision < 0:
            raise WorkflowError('A valid base revision is required.', 422)
        if issues := _issues(configuration, self.config):
            raise WorkflowError('Invalid configuration fields: ' + ', '.join(issues) + '.', 422)
        providers = _provider_status(self.config)
        if not providers[parse_spec(configuration.agent_model)[0]]:
            raise WorkflowError('Configure this model provider on the server before selecting it.', 422)
        with closing(connect(self.db_path)) as conn, conn:
            begin_write(conn)
            self._admin(actor, conn)
            latest = self._latest(conn)
            revision = latest['revision'] if latest else 0
            if revision != base_revision:
                raise WorkflowError('Configuration changed. Reload the latest revision before saving.', 409)
            if latest and not {'workspace', 'blocked_connectors'} <= provided:
                previous = AgentTuning.model_validate_json(latest['config'])
                inherited = {name: getattr(previous, name) for name in ('workspace', 'blocked_connectors') if name not in provided}
                configuration = configuration.model_copy(update=inherited)
            if issues := _issues(configuration, self.config):
                raise WorkflowError('Invalid configuration fields: ' + ', '.join(issues) + '.', 422)
            conn.execute('INSERT INTO agent_config_revisions (clinic_id, revision, config, saved_by, saved_at) '
                         'VALUES (?,?,?,?,?)', (self.config.clinic_id, revision + 1,
                         configuration.model_dump_json(), actor.id, datetime.now(UTC).isoformat()))
        return self.view(actor)
