import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'tools'))

import tofu_plan_view  # noqa: E402

PLAN = {
    'format_version': '1.2',
    'variables': {'token': {'value': 'hunter2'}},
    'prior_state': {'values': {'secret': 'hunter2'}},
    'configuration': {'x': 'hunter2'},
    'resource_changes': [{
        'address': 'a.b', 'type': 'a', 'name': 'b',
        'change': {
            'actions': ['create'],
            'before': None,
            'after': {'name': 'ok', 'password': 'hunter2', 'nested': {'k': 'v', 's': 'hunter2'},
                      'list': ['x', 'hunter2']},
            'after_sensitive': {'password': True, 'nested': {'s': True}, 'list': [False, True]},
            'after_unknown': {},
        },
    }],
    'output_changes': {'o': {'actions': ['create'], 'before': None, 'after': 'hunter2',
                             'after_sensitive': True}},
}


def test_sensitive_values_are_masked_everywhere():
    out = tofu_plan_view.view(PLAN)
    assert 'hunter2' not in repr(out)
    after = out['resource_changes'][0]['change']['after']
    assert after['name'] == 'ok'
    assert after['nested'] == {'k': 'v', 's': '(sensitive)'}
    assert after['list'] == ['x', '(sensitive)']
    assert out['output_changes']['o']['after'] == '(sensitive)'
    assert out['variables'] == ['token']


def test_document_without_resource_changes_is_refused():
    assert tofu_plan_view.view({'values': {'root_module': {}}}) is None
