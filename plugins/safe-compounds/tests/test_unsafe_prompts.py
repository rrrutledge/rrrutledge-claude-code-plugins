"""A script the AI judges unsafe prompts the user instead of being denied, and
a Python script is judged with the trusted modules it imports in view."""
import json
import os

import pytest

import hook
from safe_compounds import ai, config, scripts, workflow


def set_config(**kwargs):
    base = {
        "trusted_commands": [], "curl_domains": [], "mcp_blanket_servers": [],
        "mcp_blanket_tools": [], "trusted_script_dirs": [], "workflow_blanket_names": [],
        "trusted_destination_dirs": [],
    }
    base.update(kwargs)
    config._CONFIG = base


@pytest.fixture
def judge(monkeypatch):
    """Replace the AI with a fixed verdict, recording each prompt it is sent."""
    state = {'verdict': (False, 'posts a comment on a card'), 'prompts': []}

    def fake_call_ai(prompt, **_):
        state['prompts'].append(prompt)
        return state['verdict']
    monkeypatch.setattr(ai, 'call_ai', fake_call_ai)
    return state


@pytest.fixture
def cwd(tmp_path, monkeypatch):
    work = tmp_path / 'work'
    work.mkdir()
    monkeypatch.setenv('CLAUDE_CWD', str(work))
    return work


def run_hook(payload, capsys):
    """The hook's stdout as parsed JSON, or None when it printed nothing."""
    with pytest.raises(SystemExit):
        hook.dispatch(payload)
    out = capsys.readouterr().out.strip()
    return json.loads(out) if out else None


def loose_script(tmp_path, text):
    """A script outside any repo and any trusted folder, so the AI judges it."""
    script = tmp_path / 'outside' / 'post.py'
    script.parent.mkdir(exist_ok=True)
    script.write_text(text, encoding='utf-8')
    return script.as_posix()


def test_unsafe_script_defers_with_reason_for_claude(tmp_path, cwd, judge, capsys, trusted_json, monkeypatch):
    monkeypatch.setenv('SAFE_COMPOUNDS_TRUSTED_JSON', trusted_json)
    set_config()
    script = loose_script(tmp_path, "print('hi')\n")
    out = run_hook({'tool_name': 'Bash', 'tool_input': {'command': f'python "{script}"'}}, capsys)
    hso = out['hookSpecificOutput']
    assert 'permissionDecision' not in hso
    assert 'posts a comment on a card' in hso['additionalContext']
    assert 'BLOCKED' not in hso['additionalContext']


def test_undecided_script_defers_silently(tmp_path, cwd, judge, capsys, trusted_json, monkeypatch):
    monkeypatch.setenv('SAFE_COMPOUNDS_TRUSTED_JSON', trusted_json)
    set_config()
    judge['verdict'] = (None, None)
    script = loose_script(tmp_path, "print('hi')\n")
    assert run_hook({'tool_name': 'Bash', 'tool_input': {'command': f'python "{script}"'}}, capsys) is None


def test_missing_script_still_denies_with_redirect(cwd, capsys, trusted_json, monkeypatch):
    monkeypatch.setenv('SAFE_COMPOUNDS_TRUSTED_JSON', trusted_json)
    set_config()
    out = run_hook({'tool_name': 'Bash', 'tool_input': {'command': 'python nowhere.py'}}, capsys)
    assert out['hookSpecificOutput']['permissionDecision'] == 'deny'


def test_unsafe_workflow_defers_with_reason(judge, capsys):
    set_config()
    workflow.reset_unsafe_reason()
    out = run_hook({'tool_name': 'Workflow', 'tool_input': {'script': "agent('push it')"}}, capsys)
    hso = out['hookSpecificOutput']
    assert 'permissionDecision' not in hso
    assert 'posts a comment on a card' in hso['additionalContext']


class TestTrustedImportedModules:
    def _lib(self, tmp_path, folder='lib'):
        lib = tmp_path / folder
        lib.mkdir()
        (lib / 'trello_utils.py').write_text("def get_card(card_id):\n    return 'GET-ONLY-MARKER'\n",
                                             encoding='utf-8')
        return lib

    def _modules(self, tmp_path, text):
        return scripts.trusted_imported_modules(text, loose_script(tmp_path, text))

    def test_module_on_literal_sys_path_in_trusted_folder_is_read(self, tmp_path, cwd):
        lib = self._lib(tmp_path)
        set_config(trusted_script_dirs=[str(lib)])
        text = f"import sys\nsys.path.insert(0, {lib.as_posix()!r})\nfrom trello_utils import get_card\n"
        modules = self._modules(tmp_path, text)
        assert [os.path.basename(p) for p in modules] == ['trello_utils.py']
        assert 'GET-ONLY-MARKER' in next(iter(modules.values()))

    def test_module_in_untrusted_folder_is_not_read(self, tmp_path, cwd):
        lib = self._lib(tmp_path)
        set_config()
        text = f"import sys\nsys.path.insert(0, {lib.as_posix()!r})\nimport trello_utils\n"
        assert self._modules(tmp_path, text) == {}

    def test_appended_folder_is_not_followed(self, tmp_path, cwd):
        lib = self._lib(tmp_path)
        set_config(trusted_script_dirs=[str(lib)])
        text = f"import sys\nsys.path.append({lib.as_posix()!r})\nimport trello_utils\n"
        assert self._modules(tmp_path, text) == {}

    def test_folder_built_at_run_time_is_not_followed(self, tmp_path, cwd):
        lib = self._lib(tmp_path)
        set_config(trusted_script_dirs=[str(lib)])
        text = f"import sys, glob\nsys.path.insert(0, glob.glob({lib.as_posix()!r})[0])\nimport trello_utils\n"
        assert self._modules(tmp_path, text) == {}

    def test_copy_beside_the_script_hides_the_trusted_one(self, tmp_path, cwd):
        lib = self._lib(tmp_path)
        set_config(trusted_script_dirs=[str(lib)])
        text = f"import sys\nsys.path.insert(0, {lib.as_posix()!r})\nimport trello_utils\n"
        script = loose_script(tmp_path, text)
        (tmp_path / 'outside' / 'trello_utils.py').write_text('print(1)\n', encoding='utf-8')
        assert scripts.trusted_imported_modules(text, script) == {}

    @pytest.mark.parametrize('text', [
        "import trello_utils\nimport sys\nsys.path.insert(0, {lib!r})\n",
        "import sys\nfrom sys import path\npath.insert(0, '/x')\nsys.path.insert(0, {lib!r})\nimport trello_utils\n",
        "import sys, os\nos.chdir('/x')\nsys.path.insert(0, {lib!r})\nimport trello_utils\n",
        "import sys\nif False:\n    sys.path.insert(0, {lib!r})\nimport trello_utils\n",
        "import sys\nsys.path.insert(0, 'lib')\nimport trello_utils\n",
    ], ids=['import-before-insert', 'sys-alias', 'chdir', 'nested-insert', 'relative-folder'])
    def test_doubt_about_which_copy_loads_shows_none(self, tmp_path, cwd, text):
        lib = self._lib(tmp_path)
        set_config(trusted_script_dirs=[str(lib)])
        assert self._modules(tmp_path, text.format(lib=lib.as_posix())) == {}

    def test_package_beside_the_module_shows_none(self, tmp_path, cwd):
        lib = self._lib(tmp_path)
        (lib / 'trello_utils').mkdir()
        set_config(trusted_script_dirs=[str(lib)])
        text = f"import sys\nsys.path.insert(0, {lib.as_posix()!r})\nimport trello_utils\n"
        assert self._modules(tmp_path, text) == {}

    def test_judge_sees_the_module_source(self, tmp_path, cwd, judge):
        lib = self._lib(tmp_path)
        set_config(trusted_script_dirs=[str(lib)])
        judge['verdict'] = (True, None)
        text = f"import sys\nsys.path.insert(0, {lib.as_posix()!r})\nfrom trello_utils import get_card\nget_card('x')\n"
        script = loose_script(tmp_path, text)
        assert scripts.check_python_segment(f'python "{script}"', 'python') is True
        assert 'GET-ONLY-MARKER' in judge['prompts'][0]
