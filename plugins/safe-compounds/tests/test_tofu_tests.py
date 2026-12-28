"""`tofu test` is approved only when every `run` block it would load plans."""
import json
import os
import subprocess
import sys

import pytest

from safe_compounds import ai, tofu_tests
from safe_compounds.approve import find_test_beside_change_block, is_segment_trusted
from safe_compounds.tofu_tests import _every_run_plans
from safe_compounds.trust import SHELL_BUILTINS, TRUSTED_COMMANDS

TRUSTED = SHELL_BUILTINS | TRUSTED_COMMANDS
HOOK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'hook.py')

PLAN = 'run "a" {\n  command = plan\n}\n'
APPLY = 'run "a" {\n  command = apply\n}\n'

ALL_PLAN = [
    '',
    PLAN,
    PLAN.replace('\n', '\r\n'),
    'run "a" { command = plan }\n',
    'mock_provider "google" {}\n' + PLAN + 'run "b" {\n  command = plan # why\n  module {\n    source = "./t"\n  }\n}\n',
    'variables {\n  run = "x"\n}\n' + PLAN,
    'run "a" {\n  command = plan\n  assert {\n    condition = var.a == "}{"\n'
    '    error_message = "${join("}", [for x in var.b : "{${x}"])} $${ %%{"\n  }\n}\n',
    'run "a" {\n  command = plan\n  variables {\n    text = <<-EOT\n    run "b" {\n    EOT\n  }\n}\n',
    '/* run "b" { */\n// run "c" {\n' + PLAN,
]

NOT_ALL_PLAN = [
    APPLY,
    'run "a" {}\n',
    PLAN + APPLY,
    'run "a" {\n  # command = plan\n}\n',
    'run "a" {\n  /* a\n  command = plan\n  */\n}\n',
    'run "a" {\n  variables {\n    command = plan\n  }\n}\n',
    'run "a" {\n  command = plan == "x" ? plan : apply\n}\n',
    'run "a" {\n  command = var.command\n}\n',
    'run "a" {\n  error = "\n  command = plan\n  "\n}\n',
    'run "a" {\n  x = <<EOT\n  command = plan\nEOT\n}\n',
    'run "a" {\n  command = plan\n',
    PLAN + '}\n',
    PLAN + '/* open',
    PLAN + 'x = "open',
    PLAN + 'x = <<EOT\n',
    'run {\n  command = plan\n}\n',
    PLAN + 'variables {\n  x = "%${"/*"}"\n}\nrun "b" {}\n# */ }\n',
    PLAN + 'x = <<EOT\n${ /*\nEOT\n/* */ "" }\nEOT\n',
    PLAN + 'x = <<EOT\nEOT\x0c\nrun "b" {}\nEOT\n',
]


@pytest.mark.parametrize('text', ALL_PLAN)
def test_every_run_plans(text):
    assert _every_run_plans(text) is True


def _plans(text):
    try:
        return _every_run_plans(text)
    except ValueError:
        return False


@pytest.mark.parametrize('text', NOT_ALL_PLAN)
def test_a_run_that_may_apply(text):
    assert _plans(text) is False


@pytest.fixture
def project(tmp_path, monkeypatch):
    def write(path, text=PLAN):
        file = tmp_path / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding='utf-8')

    monkeypatch.setenv('CLAUDE_CWD', str(tmp_path))
    monkeypatch.setattr(tofu_tests, '_may_change', False)  # an in-process hook run sets it
    write('infra/a.tftest.hcl')
    write('infra/tests/b.tofutest.hcl')
    write('applies/a.tftest.hcl', APPLY)
    write('nested/tests/a.tftest.hcl', APPLY)
    write('json/a.tftest.json', '{}')
    write('other/checks/a.tftest.hcl', APPLY)
    return tmp_path


@pytest.mark.parametrize('command', [
    'tofu -chdir=infra test',
    'terraform -chdir=infra test -no-color -verbose -var env=dev',
    'tofu -chdir=infra test -test-directory=checks 2>&1',
    'timeout 600 tofu -chdir=infra test',
])
def test_plan_only_tests_are_approved(project, command):
    assert is_segment_trusted(command, TRUSTED) is True


@pytest.mark.parametrize('command', [
    'tofu -chdir=applies test',
    'tofu -chdir=nested test',
    'tofu -chdir=json test',
    'tofu -chdir=other test -test-directory=checks',
    'tofu -chdir=other test -test-directory checks',
    'tofu -chdir=infra test -test-directory=../applies',
    'tofu -chdir=infra test -test-directory=/checks',
    'tofu -chdir=infra test -test-directory=C:/checks',
    'tofu -chdir=infra test {-test-directory=checks,-verbose}',
    'tofu -chdir=infra test *',
    'tofu -chdir=infra test -test-directory=che?ks',
    'tofu -chdir=infra test extra',
    'tofu -chdir=infra/../infra test',
    'tofu -chdir=/etc/infra test',
    'tofu -chdir=infra test -test-directory=/etc/infra',
    'tofu -chdir=infra test -json-into=/etc/out.json',
    'terraform -chdir=infra test -cloud-run=app.terraform.io/org/module/provider',
])
def test_other_tests_prompt(project, command):
    assert is_segment_trusted(command, TRUSTED) is False


def _decision(command, cwd):
    data = {'tool_name': 'Bash', 'cwd': str(cwd), 'tool_input': {'command': command}}
    env = dict(os.environ, CLAUDE_CWD=str(cwd))
    out = subprocess.run([sys.executable, HOOK], input=json.dumps(data), capture_output=True,
                         text=True, env=env, cwd=str(cwd), check=True).stdout
    return json.loads(out)['hookSpecificOutput']['permissionDecision'] if out.strip() else 'prompt'


@pytest.mark.parametrize('command', [
    'tofu -chdir=infra init -backend=false -input=false -no-color; tofu -chdir=infra test -no-color',
    'tofu -chdir=infra test -no-color 2>&1 | tail -40',
    'tofu -chdir=infra test -no-color | timeout 10 tail -40',
])
def test_beside_reads_and_tofu_is_approved(project, command):
    assert _decision(command, project) == 'allow'


@pytest.mark.parametrize('name', ['TF_CLI_ARGS', 'TF_CLI_ARGS_test'])
def test_arguments_from_the_environment_prompt(project, monkeypatch, name):
    monkeypatch.setenv(name, '-test-directory=checks')
    assert is_segment_trusted('tofu -chdir=infra test', TRUSTED) is False


@pytest.mark.parametrize('command', [
    'cp applies/a.tftest.hcl infra && tofu -chdir=infra test',
    'python .tmp/gen.py && tofu -chdir=infra test -no-color | grep -E "run " && tofu -chdir=infra fmt -check',
])
def test_beside_a_segment_that_can_change_files_is_blocked(project, command):
    (project / '.tmp').mkdir()
    (project / '.tmp' / 'gen.py').write_text('print(1)\n', encoding='utf-8')
    assert _decision(command, project) == 'deny'


def test_a_redirect_that_writes_a_test_file_is_blocked(project):
    command = "printf 'run \"x\" {}' > infra/tests/a.tftest.hcl && tofu -chdir=infra test"
    assert _decision(command, project) == 'deny'


@pytest.mark.parametrize('segments', [['zzprog list'], ['zzprog list', 'tofu -chdir=infra test']])
def test_a_judge_that_changes_its_answer_raises_no_block(project, monkeypatch, segments):
    replies = iter(['DANGEROUS: unknown flag', 'SAFE: it only lists'])
    monkeypatch.delenv('SAFE_COMPOUNDS_DISABLE_AI')
    monkeypatch.setenv('SAFE_COMPOUNDS_JOURNAL', str(project / 'journal.jsonl'))
    monkeypatch.setattr(ai, 'ask', lambda *a, **k: next(replies))
    monkeypatch.setattr(tofu_tests, '_may_change', True)
    assert find_test_beside_change_block(segments, TRUSTED) is None


def test_an_applying_test_beside_a_change_prompts_not_blocks(project):
    assert _decision('cp infra/a.tftest.hcl applies && tofu -chdir=applies test', project) == 'prompt'


def test_the_two_calls_are_each_approved(project):
    (project / '.tmp').mkdir()
    (project / '.tmp' / 'gen.py').write_text('print(1)\n', encoding='utf-8')
    assert _decision('python .tmp/gen.py', project) == 'allow'
    assert _decision('tofu -chdir=infra test -no-color | grep -E "run " && tofu -chdir=infra fmt -check', project) == 'allow'
