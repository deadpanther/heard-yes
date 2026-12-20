"""The offline compiler produces metadata, preserves legacy renders, and refuses unsafe drafts."""
import copy
import json
import os
import runpy
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.business.compiler import CompileError, canonical, compile_pack, default_pack
from app.business.contracts import Pack
from app.business.legacy import export_catalog
from tests.business_pack_baseline import capture_salon
from tests.profile_baseline import dumps

BACKEND = Path(__file__).resolve().parents[1]
CLI = BACKEND.parent / 'scripts' / 'business_pack.py'
FIXTURES = Path(__file__).parent / 'fixtures'


@pytest.fixture(scope='module')
def catalogs():
    return {profile: export_catalog(profile) for profile in ('clinic', 'salon')}


def draft(catalog):
    return default_pack(catalog).model_dump(mode='json')


def refused(data, catalog, code, *, exact=False):
    with pytest.raises(CompileError) as error:
        compile_pack(Pack.model_validate(data), catalog)
    codes = {d['code'] for d in error.value.diagnostics}
    assert codes == {code} if exact else code in codes


def staff_draft(catalog):
    data = draft(catalog)
    data['forms'] = [{'id': 'message', 'schema_ref': 'staff.communication'}]
    data['binding_slots'] = [{'id': 'outbound', 'business_id': data['business_id'], 'contract': 'communication.legacy_v1'}]
    data['recipes'] = [{'id': 'message.send', 'audience': 'staff', 'entry': 'collect',
        'nodes': [{'id': 'collect', 'kind': 'collect', 'form': 'message'},
                  {'id': 'send', 'kind': 'action', 'form': 'message', 'capability': 'communication.send',
                   'protocol': 'host.staff_approved_exact_message', 'binding_slot': 'outbound'},
                  {'id': 'done', 'kind': 'terminal', 'outcome': 'completed'}],
        'edges': [{'source': 'collect', 'target': 'send', 'on': 'valid'},
                  {'source': 'send', 'target': 'done', 'on': 'authorized'}]}]
    return data


@pytest.mark.parametrize('profile', ['clinic', 'salon'])
def test_fresh_exports_and_compilations_are_byte_deterministic(catalogs, profile):
    catalog = catalogs[profile]
    assert export_catalog(profile).digest == catalog.digest
    pack = default_pack(catalog, 'my-business')
    plan = compile_pack(pack, catalog)
    assert plan.json_bytes() == compile_pack(pack, catalog).json_bytes()
    reordered = json.loads(json.dumps(pack.model_dump(mode='json'), sort_keys=True))
    assert compile_pack(Pack.model_validate(reordered), catalog).json_bytes() == plan.json_bytes()
    view = plan.as_dict()
    assert view['executable'] is False and view['business_id'] == 'my-business'
    assert view['legacy_reference'] == catalog.as_dict()['legacy_reference']
    assert {t['name'] for t in view['views']['recipe_tools']} == set(view['views']['recipes'])
    for tool in view['views']['recipe_tools']:
        recipe = view['views']['recipes'][tool['name']]
        entry = next(n for n in recipe['nodes'] if n['id'] == recipe['entry'])
        assert tool['input_schema'] == view['views']['forms'][entry['form']]['json_schema']


def test_catalog_and_artifact_cannot_be_changed_through_returned_dicts(catalogs):
    catalog = catalogs['clinic']
    original = catalog.digest
    catalog.as_dict()['capabilities'].clear()
    assert catalog.digest == original and catalog.as_dict()['capabilities']
    plan = compile_pack(default_pack(catalog), catalog)
    expected = plan.json_bytes()
    plan.as_dict()['executable'] = True
    assert plan.json_bytes() == expected and plan.as_dict()['executable'] is False


def test_clinic_reference_matches_the_original_baseline_and_actual_model_tools(catalogs):
    old = json.loads((FIXTURES / 'clinic_baseline.json').read_text())
    reference = compile_pack(default_pack(catalogs['clinic']), catalogs['clinic']).as_dict()['legacy_reference']
    assert reference['triage_prompt'] == old['triage_prompt']
    assert reference['role_prompts'] == old['role_prompts']
    for flow, agent in [('booking_and_cancel', 'scheduling'), ('refill', 'refills')]:
        view = reference['agent_views'][agent]
        calls = [call for call in old[flow]['model_calls'] if call['system'] == view['system_prompt']]
        assert calls and all(call['tools'] == view['tools'] for call in calls)


def test_salon_reference_and_scripted_flows_match_the_new_fixed_baseline(tmp_path, catalogs):
    captured = capture_salon(tmp_path)
    assert dumps(captured) + '\n' == (FIXTURES / 'salon_baseline.json').read_text()
    plan = compile_pack(default_pack(catalogs['salon']), catalogs['salon']).as_dict()
    assert plan['legacy_reference'] == captured['legacy_reference']
    for flow, agent in [('booking_and_cancel', 'scheduling'), ('communication', 'communications')]:
        view = plan['legacy_reference']['agent_views'][agent]
        calls = [call for call in captured[flow]['model_calls'] if call['system'] == view['system_prompt']]
        assert calls and all(call['tools'] == view['tools'] for call in calls)


def test_salon_authoring_catalog_has_no_clinical_schemas_roles_or_permissions(catalogs):
    data = catalogs['salon'].as_dict()
    assert {row['id'] for row in data['role_catalog']} == {
        'supervisor', 'scheduling', 'intake', 'communications', 'billing', 'knowledge', 'waitlist'}
    assert set(data['schemas']) == {f'{audience}.{kind}' for audience in ('staff', 'caller')
                                    for kind in ('billing', 'communication', 'intake', 'knowledge', 'waitlist')}
    assert data['capabilities']['communication.send']['actor_roles'] == ['operator', 'admin']
    # This narrows offline authoring only; it does not claim a live staff-route policy change.


def test_tightened_form_and_permission_policy_drive_all_derived_views(catalogs):
    catalog = catalogs['salon']
    data = staff_draft(catalog)
    data['forms'][0]['restrictions'] = [{'field': 'body', 'max_length': 120, 'privacy': 'sensitive'},
                                         {'field': 'subject', 'required': True}]
    data['restrictions'] = [{'capability': 'communication.send', 'allowed_actor_roles': ['admin']}]
    view = compile_pack(Pack.model_validate(data), catalog).as_dict()['views']
    schema = view['forms']['message']['json_schema']
    assert schema['properties']['body']['maxLength'] == 120 and 'subject' in schema['required']
    assert view['forms']['message']['privacy']['body'] == 'sensitive'
    assert view['recipe_tools'][0]['input_schema'] == schema
    assert view['action_contracts']['communication.send']['actor_roles'] == ['admin']


@pytest.mark.parametrize(('where', 'value', 'code'), [
    ('catalog_digest', 'sha256:' + '0' * 64, 'catalog_mismatch'),
    ('profile', 'salon', 'profile_mismatch'),
])
def test_catalog_and_profile_are_pinned(catalogs, where, value, code):
    data = draft(catalogs['clinic'])
    data[where] = value
    refused(data, catalogs['clinic'], code)


@pytest.mark.parametrize(('mutation', 'code'), [
    (lambda d: d['forms'][0].update(schema_ref='invented.schema'), 'unknown_schema'),
    (lambda d: d['forms'].append(copy.deepcopy(d['forms'][0])), 'duplicate_id'),
    (lambda d: d['recipes'][0]['nodes'][0].update(form='unknown'), 'unknown_form'),
    (lambda d: d['recipes'][0]['nodes'][1].update(capability='medication.prescribe'), 'unknown_capability'),
    (lambda d: d['recipes'][0]['nodes'][1].update(protocol='no_confirmation'), 'protocol_mismatch'),
    (lambda d: d['recipes'][0]['nodes'][1].update(form=d['forms'][1]['id']), 'action_schema_mismatch'),
    (lambda d: d['restrictions'].append({'capability': 'communication.send', 'allowed_actor_roles': ['caller']}), 'authority_widening'),
    (lambda d: d['forms'][0].update(restrictions=[{'field': 'invented', 'required': True}]), 'unknown_field'),
])
def test_unknown_contracts_and_widened_authority_are_refused(catalogs, mutation, code):
    data = draft(catalogs['clinic'])
    mutation(data)
    refused(data, catalogs['clinic'], code)


def test_privacy_widening_is_refused_on_an_otherwise_valid_recipe(catalogs):
    data = draft(catalogs['clinic'])
    form = next(f for f in data['forms'] if f['schema_ref'] == 'caller.monitoring')
    form['restrictions'] = [{'field': 'reported_symptoms', 'privacy': 'private'}]
    refused(data, catalogs['clinic'], 'privacy_widening', exact=True)


@pytest.mark.parametrize(('schema', 'rule'), [
    ('caller.waitlist', {'field': 'earliest_date', 'max_length': 3}),
    ('caller.monitoring', {'field': 'reported_symptoms', 'required': True}),
])
def test_form_restrictions_do_not_reinterpret_formatted_or_nullable_fields(catalogs, schema, rule):
    data = draft(catalogs['clinic'])
    form = next(f for f in data['forms'] if f['schema_ref'] == schema)
    form['restrictions'] = [rule]
    refused(data, catalogs['clinic'], 'unsupported_field_restriction', exact=True)


def test_role_restrictions_are_a_set_without_duplicate_entries(catalogs):
    data = staff_draft(catalogs['salon'])
    data['restrictions'] = [{'capability': 'communication.send', 'allowed_actor_roles': ['admin', 'admin']}]
    refused(data, catalogs['salon'], 'duplicate_actor_role', exact=True)


@pytest.mark.parametrize(('rule', 'code'), [
    ({'field': 'body', 'required': False}, 'required_field_widening'),
    ({'field': 'body', 'max_length': 5000}, 'field_constraint_widening'),
    ({'field': 'consent', 'max_length': 5}, 'unsupported_field_restriction'),
])
def test_form_constraints_cannot_be_weakened_or_reinterpreted(catalogs, rule, code):
    data = staff_draft(catalogs['salon'])
    data['forms'][0]['restrictions'] = [rule]
    refused(data, catalogs['salon'], code)


@pytest.mark.parametrize(('mutation', 'code'), [
    (lambda d: d['binding_slots'][0].update(business_id='another-business'), 'business_scope_mismatch'),
    (lambda d: d['binding_slots'][0].update(contract='arbitrary.http'), 'unknown_binding_contract'),
    (lambda d: d['recipes'][0]['nodes'][1].update(binding_slot='missing'), 'action_binding_mismatch'),
    (lambda d: d['recipes'][0].update(audience='caller'), 'capability_audience_mismatch'),
    (lambda d: d['restrictions'].append({'capability': 'communication.send', 'allowed_actor_roles': ['clinician']}), 'authority_widening'),
])
def test_staff_effect_metadata_stays_scoped_and_uses_its_host_protocol(catalogs, mutation, code):
    data = staff_draft(catalogs['salon'])
    mutation(data)
    refused(data, catalogs['salon'], code)


@pytest.mark.parametrize(('mutation', 'code'), [
    (lambda r: r.update(entry='missing'), 'unknown_entry'),
    (lambda r: r['edges'].append({'source': 'finish', 'target': 'collect', 'on': 'authorized'}), 'backward_or_cyclic_edge'),
    (lambda r: r['edges'].append(copy.deepcopy(r['edges'][0])), 'ambiguous_edge'),
    (lambda r: r['edges'][0].update(target='missing'), 'unknown_edge_endpoint'),
    (lambda r: r.update(entry='record'), 'unreachable_nodes'),
    (lambda r: r['edges'].pop(), 'nonterminal_without_edge'),
    (lambda r: r['edges'][0].update(on='authorized'), 'invalid_outcome_for_node'),
    (lambda r: r['edges'][1].update(on='declined'), 'failure_cannot_be_success'),
    (lambda r: r.update(entry='record', nodes=r['nodes'][1:], edges=r['edges'][1:]), 'action_without_collected_input'),
])
def test_recipes_are_forward_bounded_and_require_collected_inputs(catalogs, mutation, code):
    data = draft(catalogs['clinic'])
    mutation(data['recipes'][0])
    refused(data, catalogs['clinic'], code)


def test_failed_input_cannot_reach_an_action_through_a_merge(catalogs):
    data = draft(catalogs['salon'])
    recipe = data['recipes'][0]
    recipe['edges'].append({'source': 'collect', 'target': 'record', 'on': 'failed'})
    refused(data, catalogs['salon'], 'failure_cannot_be_success')


@pytest.mark.parametrize('change', [
    {'format': 'business-pack/999'}, {'profile': 'garage'}, {'module': 'evil.plugin'},
    {'url': 'https://unreviewed.invalid'}, {'scripts': ['run this']},
    {'executable': True}, {'catalog': {}},
])
def test_pack_is_data_only_with_a_closed_boundary(catalogs, change):
    with pytest.raises(ValidationError):
        Pack.model_validate({**draft(catalogs['clinic']), **change})


def test_model_copy_cannot_skip_validation_or_increase_loop_budget(catalogs):
    pack = default_pack(catalogs['clinic'])
    with pytest.raises(ValidationError):
        compile_pack(pack.model_copy(update={'format': 'unsafe'}), catalogs['clinic'])
    data = draft(catalogs['clinic'])
    data['recipes'][0]['max_collect_reasks'] = 4
    with pytest.raises(ValidationError):
        Pack.model_validate(data)
    data['recipes'][0]['max_collect_reasks'] = True
    with pytest.raises(ValidationError):
        Pack.model_validate(data)


def test_exporter_ignores_parent_secrets_env_file_and_database(tmp_path, monkeypatch, catalogs):
    sentinel = 'DO-NOT-EXPORT-SYNTHETIC-SECRET'
    database = tmp_path / 'existing.db'
    database.write_bytes(b'existing synthetic store')
    (tmp_path / '.env').write_text(f'BUSINESS_PROFILE=garage\nDATABASE_URL={sentinel}\n')
    monkeypatch.chdir(tmp_path)
    for key in ('DATABASE_URL', 'OPENAI_API_KEY', 'ANTHROPIC_API_KEY', 'STAFF_AUTH_TOKEN', 'INTEGRATION_PLUGIN_MODULES'):
        monkeypatch.setenv(key, sentinel)
    monkeypatch.setenv('DATABASE_PATH', str(database))
    monkeypatch.setenv('BUSINESS_PROFILE', 'garage')
    result = export_catalog('salon')
    assert result.digest == catalogs['salon'].digest
    assert sentinel not in canonical(result.as_dict()).decode()
    assert database.read_bytes() == b'existing synthetic store'
    assert set(p.name for p in tmp_path.iterdir()) == {'.env', 'existing.db'}


def test_pure_compiler_import_never_loads_settings_profiles_or_plugins(tmp_path):
    (tmp_path / '.env').write_text('DATABASE_URL=not-a-database\nBUSINESS_PROFILE=malformed\n')
    child = subprocess.run([sys.executable, '-c',
        "import sys; from app.business.compiler import compile_pack; "
        "assert not any(n in sys.modules for n in ['app.core.config','app.profiles','app.integrations.hub'])"],
        cwd=tmp_path, env={'PATH': os.defpath, 'PYTHONPATH': str(BACKEND)}, capture_output=True, text=True)
    assert child.returncode == 0, child.stderr


def run_cli(*args):
    return subprocess.run([sys.executable, str(CLI), *map(str, args)], capture_output=True, text=True, timeout=90)


def test_cli_exports_then_compiles_the_exact_same_artifact_and_never_overwrites(tmp_path):
    output = tmp_path / 'export'
    exported = run_cli('export', 'salon', '--output', output, '--business-id', 'example-salon')
    assert exported.returncode == 0, exported.stdout + exported.stderr
    plan = tmp_path / 'plan.json'
    compiled = run_cli('compile', output / 'pack.json', '--output', plan)
    assert compiled.returncode == 0, compiled.stdout + compiled.stderr
    assert plan.read_bytes() == (output / 'plan.json').read_bytes()
    assert json.loads(compiled.stdout)['executable'] is False
    assert run_cli('export', 'salon', '--output', output).returncode == 1
    assert run_cli('compile', output / 'pack.json', '--output', plan).returncode == 1
    assert plan.read_bytes() == (output / 'plan.json').read_bytes()


def test_cli_diagnostics_do_not_echo_authored_secret_values_or_keys(tmp_path, catalogs):
    sentinel = 'SYNTHETIC-PRIVATE-PACK-VALUE'
    data = {**draft(catalogs['salon']), sentinel: sentinel}
    pack = tmp_path / 'pack.json'
    pack.write_text(json.dumps(data))
    child = run_cli('compile', pack, '--output', tmp_path / 'plan.json')
    assert child.returncode == 1 and sentinel not in child.stdout + child.stderr
    assert json.loads(child.stdout)['diagnostics'][0]['code'] == 'extra_forbidden'
    data.pop(sentinel)
    data['catalog_digest'] = 'sha256:' + '0' * 64
    pack.write_text(json.dumps(data))
    child = run_cli('compile', pack, '--output', tmp_path / 'plan.json')
    assert child.returncode == 1 and 'catalog_mismatch' in child.stdout
    assert not (tmp_path / 'plan.json').exists()


def test_capture_timeout_is_a_safe_json_cli_failure(tmp_path, monkeypatch, capsys):
    from app.business import legacy
    sentinel = 'SYNTHETIC-PRIVATE-TIMEOUT-OUTPUT'
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired([sentinel], 60, output=sentinel, stderr=sentinel)
    monkeypatch.setattr(legacy.subprocess, 'run', timeout)
    output = tmp_path / 'export'
    monkeypatch.setattr(sys, 'argv', [str(CLI), 'export', 'salon', '--output', str(output)])
    main = runpy.run_path(str(CLI))['main']
    assert main() == 1
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {'result': 'refused', 'error': 'RuntimeError'}
    assert not captured.err and sentinel not in captured.out and not output.exists()
