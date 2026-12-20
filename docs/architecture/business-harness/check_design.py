#!/usr/bin/env python3
"""Check this proposal's syntax and cross-references. NOT an implemented pack compiler.

These checks do not resolve installed blocks, type-check schemas, enforce policy, run stubs,
validate a provider or prove engine behavior. The small protocol table is an illustrative
fixture for this example, not an application registry or an executable policy floor.
"""
import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ACTION_CONTRACTS = {
    'booking.reserve_single@1': ('booking.single_resource@1', 'host.caller_booking_confirmation@1'),
    'auto.quote_prepare@1': ('auto.quote_lifecycle@1', 'host.staff_authored_record@1'),
    'auto.quote_offer_message@1': ('communication.legacy_v1@1', 'host.staff_approved_exact_message@1'),
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_pack(pack):
    require(pack.get('format') == 'business-pack/1', 'Unknown illustrative format')
    for forbidden in ('host_reviewed_overrides', 'host_kinds', 'disabled_host_kinds'):
        require(forbidden not in pack, 'Duplicated/unsafe authoring field: ' + forbidden)
    forms = {form['id'] for form in pack['forms']}
    bindings = {binding['id']: binding['contract'] for binding in pack['binding_slots']}
    recipes = {recipe['id']: recipe for recipe in pack['recipes']}
    require(len(recipes) == len(pack['recipes']), 'Duplicate recipe ID')
    for assistant in pack['assistants']:
        require('capability_ids' not in assistant and 'books' not in assistant, 'Second direct effect/tool path')
        require(set(assistant['entry_recipes']) <= recipes.keys(), 'Unknown entry recipe')
    for scenario in pack['scenarios']:
        require(scenario['recipe'] in recipes, 'Unknown scenario recipe')
    for recipe in recipes.values():
        nodes = {node['id']: node for node in recipe['nodes']}
        require(len(nodes) == len(recipe['nodes']), 'Duplicate node ID')
        require(recipe['entry'] in nodes, 'Unknown entry node')
        require(len(nodes) <= recipe['limits']['max_nodes'] <= 16, 'V1 node bound exceeded')
        order = {name: index for index, name in enumerate(nodes)}
        require(0 < recipe['limits']['max_collect_reasks'] <= 3, 'Unbounded collection retries')
        reachable = {recipe['entry']}
        edges = recipe['edges']
        for edge in edges:
            require(edge['from'] in nodes and edge['to'] in nodes, 'Unknown edge endpoint')
            require(order[edge['from']] < order[edge['to']], 'Backward/cyclic recipe edge')
        for node in recipe['nodes']:
            require(node['kind'] in {'collect', 'read', 'compute', 'action', 'await_event', 'terminal', 'handoff'},
                    'Unknown primitive')
            if 'form' in node:
                require(node['form'] in forms, 'Unknown form')
            if node['kind'] == 'action':
                require(node['capability'] in ACTION_CONTRACTS, 'Unknown example action')
                contract, protocol = ACTION_CONTRACTS[node['capability']]
                require(bindings.get(node['binding']) == contract, 'Action/binding mismatch')
                require(node.get('protocol') == protocol, 'Wrong host protocol for action')
            refs = list(node.get('inputs', {}).values()) + [node.get('scope')]
            for value in refs:
                if isinstance(value, str) and value.startswith('$'):
                    producer = value[1:].split('.')[0]
                    require(producer in nodes and order[producer] < order[node['id']], 'Invalid/forward data reference')
            if node['id'] in reachable:
                reachable.update(edge['to'] for edge in edges if edge['from'] == node['id'])
        require(reachable == set(nodes), 'Unreachable example node')


def main():
    source = (ROOT / 'interfaces.py').read_text()
    tree = ast.parse(source)
    compile(tree, str(ROOT / 'interfaces.py'), 'exec')  # syntax only, never execute
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [node.module] if isinstance(node, ast.ImportFrom) else [alias.name for alias in node.names]
            require(all(name.split('.')[0] in {'__future__', 'dataclasses', 'pathlib', 'typing'} for name in names),
                    'Unexpected sketch dependency')
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body[1:] if ast.get_docstring(node) else node.body
            require(len(body) == 1 and isinstance(body[0], ast.Raise) and
                    isinstance(body[0].exc, ast.Name) and body[0].exc.id == 'NotImplementedError',
                    'Sketch method has implementation: ' + node.name)
    pack = json.loads((ROOT / 'example-pack.json').read_text())
    check_pack(pack)
    # Show the static checks can reject these inconsistencies; this is not a runtime policy test.
    mutations = []
    wrong_protocol = json.loads(json.dumps(pack))
    wrong_protocol['recipes'][0]['nodes'][2]['protocol'] = 'host.skip_confirmation@1'
    mutations.append(wrong_protocol)
    cycle = json.loads(json.dumps(pack))
    cycle['recipes'][0]['edges'].append({'from': 'offer', 'on': 'retry', 'to': 'book'})
    mutations.append(cycle)
    direct_effect = json.loads(json.dumps(pack))
    direct_effect['assistants'][0]['capability_ids'] = ['booking.reserve_single@1']
    mutations.append(direct_effect)
    for mutation in mutations:
        try:
            check_pack(mutation)
        except ValueError:
            continue
        raise ValueError('A deliberately inconsistent design example was accepted')
    print('Design checks passed: sketch/JSON syntax, example references/forward graph/protocol fixture, '
          'three static negative cases. No engine or stub executed.')


if __name__ == '__main__':
    main()
