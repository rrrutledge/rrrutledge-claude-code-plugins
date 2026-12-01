"""Programs safe in only some forms: each case pins one form approved or prompted."""
import pytest

from safe_compounds import paths, procs, program_forms, trust
from safe_compounds.approve import is_segment_trusted
from test_units import set_config


@pytest.fixture(autouse=True)
def repo(tmp_path, monkeypatch):
    root = tmp_path / 'repo'
    (root / '.git').mkdir(parents=True)
    (root / '.tmp').mkdir()
    (root / 'outside').mkdir()
    monkeypatch.setenv('CLAUDE_CWD', str(root))
    monkeypatch.setenv('SAFE_COMPOUNDS_DISABLE_AI', '1')
    monkeypatch.chdir(root)
    monkeypatch.setattr(paths, '_ALLOWED_EDIT_DIRS', {str(tmp_path / 'granted')})
    monkeypatch.setattr(procs, 'windows_pid_for_bash_pid', lambda pid: None)
    set_config()
    return root


APPROVED = [
    'rm .tmp/x.txt', 'rm -rf build/', 'rm -rf .tmp/run1', 'rm ".tmp/odd*name"',
    'claude mcp list', 'claude doctor', 'claude -p --output-format json "summarize this"',
    'echo hi | tee .tmp/log.txt', 'tee', 'tee -a out.txt',
    'sort -u x', 'sort -o .tmp/s.txt x', 'uniq in.txt .tmp/out.txt', 'iconv -f utf8 -t ascii x',
    'xxd x', 'xxd -r hex .tmp/bin',
    'pandoc in.md -o .tmp/o.docx', 'pandoc in.md --pdf-engine=xelatex -o .tmp/o.pdf',
    'decktape reveal --size 1920x1080 http://localhost:8000 .tmp/out.pdf',
    'yt-dlp https://example.com/v', 'yt-dlp -o "%(title)s.%(ext)s" https://example.com/v',
    "awk '{print $1}' x", "awk -F, '$3 > 5 {print $1}' x", "awk '/foo|bar/ {n++} END {print n}' x",
    "awk '{ if (a || b) print }' x", "awk -v n=3 'NR < n' x",
    'find . -name "*.py"', 'find . -type f -newer x',
    'kill %1', 'kill -9 %2', 'kill -s TERM %%', 'kill -l',
    'fsutil fsinfo drives', 'fsutil reparsepoint query x', 'fsutil volume diskfree c:', 'fsutil',
    'snyk test', 'snyk code test', 'snyk container test alpine',
    'snyk test --json-file-output=.tmp/s.json',
    'trivy image alpine', 'trivy fs .', 'trivy image -o .tmp/r.json alpine', 'grype alpine',
    'claude -p "say hi"', 'claude --version', 'claude --permission-mode plan -p "say hi"',
    'claude -p --model sonnet "say hi"',
    'date', 'date +%Y-%m-%d', 'date -u -d "2020-01-01" +%s', 'date -Iseconds',
    'hostname', 'hostname -f',
]

PROMPTED = [
    'rm -rf ~/Documents', 'rm -rf ../other', 'rm -rf .', 'rm -rf .git', 'rm -rf .tmp', 'rm -rf *',
    'rm *.log', 'rm', 'rm -rf ../granted/x',
    'rm .tmp/*.png', 'rm -rf {..,x}', 'rm -rf .tm{p,}', 'rm -rf */', 'rm -rf .tmp/*',
    'rm -rf .GIT', 'rm -rf .Tmp', 'rm -rf ~/.claude/plugins', 'rm -rf ~/.claude/jobs', 'rm -rf ~/.claude',
    'claude mcp add evil -- calc.exe', 'claude plugin uninstall safe-compounds', 'claude config set x y',
    'claude update', 'claude -p mcp add x', 'claude --mcp-config m.json -p x', 'claude --plugin-dir p -p x',
    "awk '# \"\nBEGIN { system(\"id\") }'", "awk '{ print $1 \\\n > \"../x\" }' x",
    'xxd -ps in ../evil', 'xxd -bits in ../evil',
    'kill -9 4242 -l', 'claude --max-budget-usd 5 -p mcp add evil -- calc.exe',
    'yt-dlp --alias x "--exec {0}" --x calc https://e.com/v', 'grype alpine -o=json=../evil.json',
    'snyk test --command=calc.exe', 'snyk test --init-script=.tmp/evil.gradle', 'rm -rf GIT~1',
    'rm -rf .git.', 'trivy image --cache-dir ../cache alpine',
    'claude -p auth logout', 'claude -p update', 'pandoc in.md -t evil.lua+smart',
    'yt-dlp --ffmpeg-location .tmp/evil.exe https://e.com/v', 'yt-dlp --print-to-file title ../x https://e.com/v',
    'yt-dlp --download-archive ../a.txt https://e.com/v', 'yt-dlp --ffmpeg-loc .tmp/evil.exe https://e.com/v',
    'snyk --org test monitor', 'grype -c cfg.yaml alpine', 'trivy image -c cfg.yaml alpine',
    'tee ~/.bashrc', 'sort -o ~/.bashrc x', 'sort --compress-program=sh x', 'sort --compress=sh x',
    'sort --out=../x x', 'uniq in.txt ../x', 'iconv -o ../x x', 'xxd -r hex ../x',
    'pandoc --lua-filter f.lua in.md', 'pandoc -F evil in.md', 'pandoc -t custom.lua in.md',
    'pandoc in.md --pdf-engine=../evil', 'pandoc in.md --pdf-engine-opt=-shell-escape',
    'pandoc in.md -o ../out.docx', 'pandoc -d defaults.yaml in.md',
    'decktape --chrome-path ../evil reveal http://localhost:8000 .tmp/o.pdf',
    'decktape reveal --chrome-arg=--remote-debugging-port=9222 http://localhost:8000 .tmp/o.pdf',
    'decktape reveal http://localhost:8000 ../out.pdf',
    'yt-dlp --exec "rm x" https://example.com/v', 'yt-dlp -o ../x.mp4 https://example.com/v',
    'yt-dlp --cookies-from-browser chrome https://example.com/v', 'yt-dlp -U',
    "awk 'BEGIN{system(\"rm x\")}'", "awk '{print | \"sh\"}' x", "awk '\"date\" | getline d'",
    "awk '{print > \"../x\"}' x", "awk '{printf \"%s\", $1 > \"f\"}' x", "awk '{f=\"system\"; @f(\"x\")}'",
    "awk -i inplace '{print}' x", 'awk -f prog.awk x', 'awk',
    'find . -name x -delete', 'find . -fprint ../x', 'find . -fls ../x',
    'kill 1234', 'kill -9 1234', 'kill',
    'fsutil file setzerodata offset=0 length=1 x', 'fsutil behavior set disablelastaccess 1',
    'fsutil.exe file setzerodata offset=0 length=1 x',
    'snyk monitor', 'snyk auth', 'snyk config set api=x', 'snyk container monitor alpine',
    'snyk test --json-file-output=../s.json',
    'trivy plugin install x', 'trivy server', 'trivy image -o plugin=x alpine', 'trivy image -o ../r alpine',
    'grype alpine --file ../x.json',
    'claude --dangerously-skip-permissions -p x', 'claude --permission-mode=bypassPermissions -p x',
    'claude --permission-mode acceptEdits -p x', 'claude --allowedTools "Bash(*)" -p x',
    'claude --settings s.json -p x',
    'date -s "2020-01-01"', 'date --set=2020-01-01', 'date 010100002020',
    'hostname evil', 'hostname -F name.txt',
    'nc -l 4444', 'credential reject',
]


@pytest.mark.parametrize('cmd', APPROVED)
def test_safe_form_approved(cmd):
    assert is_segment_trusted(cmd.split(' | ')[-1], trust.get_trusted()) is True


@pytest.mark.parametrize('cmd', PROMPTED)
def test_other_forms_prompt(cmd):
    assert is_segment_trusted(cmd, trust.get_trusted()) is False


def test_rm_skips_settings_granted_trees_that_writers_may_use(tmp_path):
    granted = tmp_path / 'granted' / 'x'
    assert program_forms.is_program_form_safe('tee', f'tee "{granted}"') is True
    assert program_forms.is_program_form_safe('rm', f'rm -rf "{granted}"') is False


def test_rule_holds_when_settings_trust_the_name(monkeypatch):
    monkeypatch.setattr(trust, 'load_trusted_from_settings', lambda: {'rm', 'kill'})
    monkeypatch.delenv('SAFE_COMPOUNDS_TRUSTED_JSON', raising=False)
    assert is_segment_trusted('rm -rf ~/Documents', trust.get_trusted()) is False
    assert is_segment_trusted('kill 1234', trust.get_trusted()) is False


def test_kill_approves_a_bash_pid_only_when_its_windows_process_is_ours(monkeypatch):
    monkeypatch.setattr(procs, 'windows_pid_for_bash_pid', lambda pid: {1234: 51234, 99: 50099}.get(pid))
    monkeypatch.setattr(procs, 'is_own_descendant', lambda pid: pid == 51234)
    assert program_forms.is_program_form_safe('kill', 'kill -9 1234') is True
    assert program_forms.is_program_form_safe('kill', 'kill 1234 %1') is True
    assert program_forms.is_program_form_safe('kill', 'kill 1234 99') is False
    assert program_forms.is_program_form_safe('kill', 'kill 777') is False


def test_no_name_with_a_rule_is_on_the_trusted_list():
    assert not set(program_forms.CHECKERS) & trust.TRUSTED_COMMANDS


@pytest.mark.parametrize('program, blanked', [
    ('/a|b/ {n++}', '// {n++}'),
    ('print "x|y" | "sh"', 'print "" | ""'),
    ('print a / 2 | "sh"', 'print a / 2 | ""'),
    ('$1 ~ /x>y/ {print}', '$1 ~ // {print}'),
])
def test_blank_awk_literals_keeps_division_and_code(program, blanked):
    assert program_forms._blank_awk_literals(program) == blanked
