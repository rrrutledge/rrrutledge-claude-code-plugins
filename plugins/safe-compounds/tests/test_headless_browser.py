"""Unit tests for the headless-browser render checker and for first_word's
handling of a quoted executable path that contains spaces."""
import os
import sys
import tempfile

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PLUGIN_DIR = os.path.dirname(TESTS_DIR)
sys.path.insert(0, PLUGIN_DIR)

from safe_compounds.shell import first_word  # noqa: E402
from safe_compounds.commands import is_headless_browser_safe  # noqa: E402

EDGE = '"/c/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"'
OUT = 'C:\\\\Users\\\\russe\\\\.claude\\\\jobs\\\\abc\\\\tmp\\\\light.png'
PAGE = 'file:///C:/Users/russe/dev/repo/.tmp/page.html'


class TestFirstWordQuotedPath:
    def test_quoted_path_with_spaces(self):
        assert first_word(EDGE + ' --headless x') == 'msedge'

    def test_single_quoted_path_with_spaces(self):
        assert first_word("'/c/Program Files/x/tool.exe' arg") == 'tool'

    def test_unquoted_path_unchanged(self):
        assert first_word('/usr/bin/git status') == 'git'


class TestHeadlessBrowser:
    def test_screenshot_to_jobs_dir_of_local_file(self):
        seg = f'{EDGE} --headless=new --disable-gpu --screenshot="{OUT}" --window-size=1200,7000 "{PAGE}"'
        assert is_headless_browser_safe(seg) is True

    def test_dark_mode_flags(self):
        seg = (f'{EDGE} --headless=new --force-dark-mode '
               f'--blink-settings=preferredColorScheme=0 --screenshot="{OUT}" "{PAGE}"')
        assert is_headless_browser_safe(seg) is True

    def test_localhost_page(self):
        assert is_headless_browser_safe(f'{EDGE} --headless --screenshot="{OUT}" http://localhost:3000/') is True

    def test_page_with_an_escaped_space(self):
        page = PAGE.replace('page.html', 'my%20page.html')
        assert is_headless_browser_safe(f'{EDGE} --headless --screenshot="{OUT}" "{page}"') is True

    def test_escaped_name_of_a_credential_store_prompts(self):
        home = os.path.expanduser('~').replace('\\', '/').lstrip('/')
        seg = f'{EDGE} --headless --screenshot="{OUT}" "file:///{home}/%2Essh/id_rsa"'
        assert is_headless_browser_safe(seg) is False

    def test_two_slash_address_names_a_host_and_prompts(self):
        assert is_headless_browser_safe(f'{EDGE} --headless --screenshot="{OUT}" file://tmp/page.html') is False

    def test_page_on_a_network_share_prompts(self):
        seg = f'{EDGE} --headless --screenshot="{OUT}" file:////server/share/.tmp/p.html'
        assert is_headless_browser_safe(seg) is False

    def test_tab_inside_an_address_prompts(self):
        page = PAGE.replace('page.html', 'pa\tge.html')
        assert is_headless_browser_safe(f'{EDGE} --headless --screenshot="{OUT}" "{page}"') is False

    def test_not_headless_prompts(self):
        assert is_headless_browser_safe(f'{EDGE} --screenshot="{OUT}" "{PAGE}"') is False

    def test_screenshot_outside_trusted_dir_prompts(self):
        seg = f'{EDGE} --headless --screenshot="C:\\\\Windows\\\\System32\\\\x.png" "{PAGE}"'
        assert is_headless_browser_safe(seg) is False

    def test_remote_url_prompts(self):
        assert is_headless_browser_safe(f'{EDGE} --headless --screenshot="{OUT}" https://example.com') is False

    def test_debugging_port_prompts(self):
        seg = f'{EDGE} --headless --remote-debugging-port=9222 --screenshot="{OUT}" "{PAGE}"'
        assert is_headless_browser_safe(seg) is False

    def test_user_data_dir_prompts(self):
        seg = f'{EDGE} --headless --user-data-dir=C:\\\\x --screenshot="{OUT}" "{PAGE}"'
        assert is_headless_browser_safe(seg) is False

    def test_user_data_dir_in_tmp_scratch_approved(self):
        seg = (f'{EDGE} --headless=new --no-pdf-header-footer '
               f'--user-data-dir="C:/Users/russe/docs/Election 2026/.tmp/edge-pdf" '
               f'--print-to-pdf="{OUT}" "{PAGE}?print=1"')
        assert is_headless_browser_safe(seg) is True

    def test_chrome_pdf_with_first_run_flags_approved(self):
        chrome = '"/c/Program Files/Google/Chrome/Application/chrome.exe"'
        seg = (f'{chrome} --headless=new --disable-gpu --no-first-run --no-default-browser-check '
               f'--user-data-dir="C:/Users/russe/docs/Election 2026/.tmp/chrome-pdf-profile" '
               f'--no-pdf-header-footer --print-to-pdf="{OUT}" "{PAGE}"')
        assert is_headless_browser_safe(seg) is True

    def test_no_page_prompts(self):
        assert is_headless_browser_safe(f'{EDGE} --headless --screenshot="{OUT}"') is False

    def test_other_program_not_matched(self):
        assert is_headless_browser_safe('notepad --headless x') is False

    def test_profile_under_a_temp_variable_approved(self, monkeypatch):
        monkeypatch.setenv('SCRATCH', tempfile.gettempdir().replace('\\', '/'))
        seg = f'{EDGE} --headless --user-data-dir="$SCRATCH/p" --screenshot="{OUT}" "{PAGE}"'
        assert is_headless_browser_safe(seg) is True
