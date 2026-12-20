"""Pure offline compilation. No settings, runtime imports, credentials, database or executor.

A Catalog is trusted operator/installed-code input, never supplied by an authored pack. The CLI
captures it afresh from installed legacy code and does not accept a catalog-file input. Digests
provide deterministic integrity, not provenance or permission to execute the resulting artifact.
"""
import copy
import hashlib
import json
from dataclasses import dataclass

from app.business.contracts import Action, Collect, Pack, Terminal


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False,
                      allow_nan=False).encode('utf-8')


def digest(value) -> str:
    return 'sha256:' + hashlib.sha256(canonical(value)).hexdigest()


@dataclass(frozen=True)
class Catalog:
    """Opaque immutable snapshot of reviewed installed metadata; accessors return copies."""
    _data: bytes

    @classmethod
    def from_installed_metadata(cls, metadata: dict):
        return cls(canonical(metadata))

    @property
    def digest(self) -> str:
        return 'sha256:' + hashlib.sha256(self._data).hexdigest()

    def as_dict(self) -> dict:
        return json.loads(self._data)


@dataclass(frozen=True)
class Artifact:
    _data: bytes

    @property
    def digest(self) -> str:
        return 'sha256:' + hashlib.sha256(self._data).hexdigest()

    def as_dict(self) -> dict:
        return json.loads(self._data)

    def json_bytes(self) -> bytes:
        return self._data


class CompileError(ValueError):
    """Structured safe diagnostics. Never include authored values or legacy content in errors."""
    def __init__(self, diagnostics: list[dict]):
        self.diagnostics = tuple(copy.deepcopy(diagnostics))
        super().__init__('Business pack compilation refused: ' + ', '.join(d['code'] for d in diagnostics))


def _unique(items, path: str, errors: list[dict]) -> dict:
    result = {}
    for index, item in enumerate(items):
        if item.id in result:
            errors.append({'path': f'{path}/{index}/id', 'code': 'duplicate_id'})
        result[item.id] = item
    return result


def compile_pack(pack: Pack, catalog: Catalog) -> Artifact:
    """Validate an offline draft and derive forms/tools/flow metadata from one catalog.

    Legacy renders are sealed compatibility REFERENCES, not regenerated prompts for a new flow.
    Output is permanently marked executable=false. No activation or application loader exists.
    """
    # Pydantic copy/construct can skip validation. Reparse a canonical snapshot at this boundary.
    pack = Pack.model_validate_json(canonical(pack.model_dump(mode='json')))
    source = catalog.as_dict()
    errors = []
    def error(path, code):
        errors.append({'path': path, 'code': code})
    if pack.catalog_digest != catalog.digest:
        error('/catalog_digest', 'catalog_mismatch')
    if pack.profile != source['profile']:
        error('/profile', 'profile_mismatch')
    forms = _unique(pack.forms, '/forms', errors)
    slots = _unique(pack.binding_slots, '/binding_slots', errors)
    _unique(pack.recipes, '/recipes', errors)
    capabilities = source['capabilities']
    restrictions = {}
    for index, restriction in enumerate(pack.restrictions):
        cap = capabilities.get(restriction.capability)
        path = f'/restrictions/{index}'
        if restriction.capability in restrictions:
            error(path, 'duplicate_restriction')
        if len(restriction.allowed_actor_roles) != len(set(restriction.allowed_actor_roles)):
            error(path + '/allowed_actor_roles', 'duplicate_actor_role')
        restrictions[restriction.capability] = restriction.allowed_actor_roles
        if cap is None:
            error(path, 'unknown_capability')
        elif not set(restriction.allowed_actor_roles) <= set(cap['actor_roles']):
            error(path, 'authority_widening')
    for index, slot in enumerate(pack.binding_slots):
        if slot.business_id != pack.business_id:
            error(f'/binding_slots/{index}', 'business_scope_mismatch')
        if slot.contract not in source['binding_contracts']:
            error(f'/binding_slots/{index}/contract', 'unknown_binding_contract')
    rendered_forms = {}
    for index, form in enumerate(pack.forms):
        path = f'/forms/{index}'
        base = source['schemas'].get(form.schema_ref)
        if base is None:
            error(path + '/schema_ref', 'unknown_schema')
            continue
        schema = copy.deepcopy(base['json_schema'])
        privacy = {name: base['privacy'] for name in schema.get('properties', {})}
        seen = set()
        for ri, rule in enumerate(form.restrictions):
            rp = f'{path}/restrictions/{ri}'
            if rule.field in seen:
                error(rp, 'duplicate_field_restriction')
            seen.add(rule.field)
            field = schema.get('properties', {}).get(rule.field)
            if field is None:
                error(rp, 'unknown_field')
                continue
            required = set(schema.get('required', []))
            if rule.required is False and rule.field in required:
                error(rp, 'required_field_widening')
            if rule.required is True:
                # Presence alone would still allow null in a union; do not reinterpret its meaning.
                if field.get('type') not in ('string', 'integer', 'number', 'boolean', 'array', 'object'):
                    error(rp, 'unsupported_field_restriction')
                else:
                    schema['required'] = sorted(required | {rule.field})
            if rule.privacy == 'private' and privacy[rule.field] == 'sensitive':
                error(rp, 'privacy_widening')
            elif rule.privacy:
                privacy[rule.field] = rule.privacy
            for attr, keyword, field_type in [('max_length', 'maxLength', 'string'),
                                                ('minimum', 'minimum', 'integer'),
                                                ('maximum', 'maximum', 'integer')]:
                value = getattr(rule, attr)
                if value is None:
                    continue
                if field.get('type') != field_type or 'format' in field:
                    error(rp, 'unsupported_field_restriction')
                    continue
                old = field.get(keyword)
                if old is not None and (value < old if keyword == 'minimum' else value > old):
                    error(rp, 'field_constraint_widening')
                else:
                    field[keyword] = value
            if field.get('minimum', float('-inf')) > field.get('maximum', float('inf')):
                error(rp, 'empty_field_range')
            if field.get('minLength', 0) > field.get('maxLength', float('inf')):
                error(rp, 'empty_field_range')
        rendered_forms[form.id] = {'schema_ref': form.schema_ref, 'json_schema': schema, 'privacy': privacy,
                                   'audience': base['audience']}
    recipe_views = {}
    for index, recipe in enumerate(pack.recipes):
        path = f'/recipes/{index}'
        nodes = _unique(recipe.nodes, path + '/nodes', errors)
        order = {name: i for i, name in enumerate(nodes)}
        if recipe.entry not in nodes:
            error(path + '/entry', 'unknown_entry')
        reachable = {recipe.entry}
        outgoing = {name: [] for name in nodes}
        predecessors = {name: [] for name in nodes}
        cases = set()
        for ei, edge in enumerate(recipe.edges):
            ep = f'{path}/edges/{ei}'
            if edge.source not in nodes or edge.target not in nodes:
                error(ep, 'unknown_edge_endpoint')
                continue
            if order[edge.source] >= order[edge.target]:
                error(ep, 'backward_or_cyclic_edge')
            if (edge.source, edge.on) in cases:
                error(ep, 'ambiguous_edge')
            cases.add((edge.source, edge.on))
            outgoing[edge.source].append(edge.target)
            predecessors[edge.target].append(edge.source)
            source_node, target_node = nodes[edge.source], nodes[edge.target]
            valid_outcomes = {'valid', 'failed'} if isinstance(source_node, Collect) else {'authorized', 'declined', 'failed'}
            if isinstance(source_node, Terminal) or edge.on not in valid_outcomes:
                error(ep, 'invalid_outcome_for_node')
            if edge.on in {'failed', 'declined'} and (not isinstance(target_node, Terminal) or target_node.outcome == 'completed'):
                error(ep, 'failure_cannot_be_success')
        available_forms = {}
        for ni, node in enumerate(recipe.nodes):
            np = f'{path}/nodes/{ni}'
            parents = predecessors[node.id]
            ready = set.intersection(*(available_forms.get(parent, set()) for parent in parents)) if parents else set()
            if node.id == recipe.entry:
                ready = set()
            if isinstance(node, (Collect, Action)):
                form = forms.get(node.form)
                view = rendered_forms.get(node.form)
                if form is None or view is None:
                    error(np + '/form', 'unknown_form')
                elif view['audience'] != recipe.audience:
                    error(np + '/form', 'form_audience_mismatch')
                if isinstance(node, Action):
                    if node.form not in ready:
                        error(np, 'action_without_collected_input')
                    cap = capabilities.get(node.capability)
                    if cap is None:
                        error(np, 'unknown_capability')
                        continue
                    if node.protocol != cap['protocol']:
                        error(np + '/protocol', 'protocol_mismatch')
                    if recipe.audience not in cap['audiences']:
                        error(np, 'capability_audience_mismatch')
                    if form and form.schema_ref != cap['input_schema']:
                        error(np, 'action_schema_mismatch')
                    if cap['binding_contract'] is not None:
                        slot = slots.get(node.binding_slot)
                        if slot is None or slot.contract != cap['binding_contract']:
                            error(np, 'action_binding_mismatch')
                    elif node.binding_slot is not None:
                        error(np, 'unexpected_binding')
            if isinstance(node, Terminal) and outgoing[node.id]:
                error(np, 'terminal_has_edges')
            if not isinstance(node, Terminal) and not outgoing[node.id]:
                error(np, 'nonterminal_without_edge')
            available_forms[node.id] = ready | ({node.form} if isinstance(node, Collect) else set())
        # Traverse irrespective of authored ordering; ordering is separately checked above.
        pending = list(reachable)
        while pending:
            for target in outgoing.get(pending.pop(), []):
                if target not in reachable:
                    reachable.add(target)
                    pending.append(target)
        if reachable != set(nodes):
            error(path, 'unreachable_nodes')
        recipe_views[recipe.id] = recipe.model_dump(mode='json')
    if errors:
        raise CompileError(errors)
    tools = []
    for recipe in pack.recipes:
        first = next(n for n in recipe.nodes if n.id == recipe.entry)
        schema = rendered_forms[first.form]['json_schema'] if isinstance(first, Collect) else {'type': 'object', 'properties': {}, 'additionalProperties': False}
        tools.append({'name': recipe.id, 'audience': recipe.audience, 'input_schema': copy.deepcopy(schema)})
    document = {
        'format': 'offline-business-plan/1', 'executable': False,
        'business_id': pack.business_id, 'profile': pack.profile,
        'pack_digest': digest(pack.model_dump(mode='json')), 'catalog_digest': catalog.digest,
        'source_digest': source['source_digest'],
        'legacy_reference': copy.deepcopy(source['legacy_reference']),
        'views': {'forms': rendered_forms, 'recipe_tools': tools, 'recipes': recipe_views,
                  'role_catalog': copy.deepcopy(source['role_catalog']),
                  'action_contracts': {name: {**copy.deepcopy(spec), 'actor_roles': list(restrictions.get(name, spec['actor_roles']))}
                                       for name, spec in sorted(capabilities.items())}},
        'binding_slots': [s.model_dump(mode='json') for s in pack.binding_slots],
        'restrictions': [r.model_dump(mode='json') for r in pack.restrictions],
        'limitations': ['Offline metadata only; no runtime loader, executors or activation.',
                        'Legacy references are unchanged existing renders, not prompts for new recipes.',
                        'Catalog supplied by trusted installed code; hashes are not provenance attestation.'],
    }
    return Artifact(canonical(document))


def default_pack(catalog: Catalog, business_id: str | None = None) -> Pack:
    data = catalog.as_dict()
    forms, recipes = [], []
    for kind in data['caller_kinds']:
        name = 'request.' + kind
        forms.append({'id': name, 'schema_ref': 'caller.' + kind})
        recipes.append({'id': name, 'audience': 'caller', 'entry': 'collect',
            'nodes': [{'id': 'collect', 'kind': 'collect', 'form': name},
                      {'id': 'record', 'kind': 'action', 'form': name, 'capability': 'request.' + kind,
                       'protocol': 'host.caller_request_confirmation'},
                      {'id': 'finish', 'kind': 'terminal', 'outcome': 'completed'}],
            'edges': [{'source': 'collect', 'target': 'record', 'on': 'valid'},
                      {'source': 'record', 'target': 'finish', 'on': 'authorized'}]})
    return Pack.model_validate({'format': 'business-pack.offline/1', 'business_id': business_id or data['profile'],
        'profile': data['profile'], 'catalog_digest': catalog.digest, 'forms': forms, 'recipes': recipes})
