"""Programs safe in only some forms: each case pins one form approved or prompted."""
import os
import subprocess

import pytest

from safe_compounds import enforce, paths, procs, program_forms, shell, trust
from safe_compounds.approve import is_segment_trusted
from _runner import make_folder_link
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
    monkeypatch.setattr(paths, '_ALLOWED_EDIT_RULES', {(str(tmp_path / 'granted'), ())})
    monkeypatch.setattr(procs, 'git_bash_processes', dict)
    set_config()
    return root


APPROVED = [
    'rm .tmp', 'rm -f .tmp', 'rm -fv outside/.tmp', 'rm .tmp/x.txt', 'rm -rf build/', 'rm -rf .tmp/run1', 'rm ".tmp/odd*name"',
    'rm -f tests/test_x.py.tmp.*', 'rm .tmp/*.png', 'rm -fv .tmp/shot-?.png', 'rm -f run.log*',
    'rm --force -- ./*.log',
    'claude mcp list', 'claude doctor',
    'echo hi | tee .tmp/log.txt', 'tee', 'tee -a out.txt',
    'sort -u x', 'sort -o .tmp/s.txt x', 'uniq in.txt .tmp/out.txt', 'iconv -f utf8 -t ascii x',
    'xxd x', 'xxd -r hex .tmp/bin',
    'pandoc in.md -o .tmp/o.docx', 'pandoc in.md --pdf-engine=xelatex -o .tmp/o.pdf',
    'decktape reveal --size 1920x1080 http://localhost:8000 .tmp/out.pdf',
    'yt-dlp https://example.com/v', 'yt-dlp -o "%(title)s.%(ext)s" https://example.com/v',
    'yt-dlp --print title https://e.com/v', 'yt-dlp --print-to-file "%(duration)s" meta.txt https://e.com/v',
    'yt-dlp -P .tmp/run -o opening --print-to-file "%(id)s %(chapters)s" meta.txt https://e.com/v',
    'yt-dlp -P temp:part -o "subtitle:%(id)s" https://e.com/v',
    'yt-dlp --no-playlist --skip-download --print "%(channel)s,%(id)s" https://example.com/v',
    "awk '{print $1}' x", "awk -F, '$3 > 5 {print $1}' x", "awk '/foo|bar/ {n++} END {print n}' x",
    "awk '{ if (a || b) print }' x", "awk -v n=3 'NR < n' x",
    "awk '/a[0-9]+[]]|[[:space:]]/ {print $1/2 \" MB\"}' x", "awk '{x = /a|b/ ? 1 : /c>d/; print x}' x",
    "awk '/inet / {print $2}' x",
    "awk '{if (h) printf \"%d\\n\", n/3.6, h; h = $0; n = 0} END {printf \"%d\\n\", n/3.6}' x",
    "awk '{n /= 2; a[1] /= 2; print $0/2; x = a[1] /3}' x",
    "awk '{print}' /srv/notes/*.html", "awk -F, '{print $1}' logs/app?.csv x", 'awk \'{print}\' "$HOME/notes"/*.html',
    'find . -name "*.py"', 'find . -type f -newer x',
    'find /srv/app*/logs/ -maxdepth 1', 'find src/app* -type f', 'find ~/notes*/ -name "*.md"',
    'find src/v? -name x',
    'kill %1', 'kill -9 %2', 'kill -s TERM %%', 'kill -l',
    'fsutil fsinfo drives', 'fsutil reparsepoint query x', 'fsutil volume diskfree c:', 'fsutil',
    'snyk test', 'snyk code test', 'snyk container test alpine',
    'snyk test --json-file-output=.tmp/s.json',
    'trivy image alpine', 'trivy fs .', 'trivy image -o .tmp/r.json alpine', 'grype alpine',
    'claude --version', 'claude --version --debug-file=.tmp/d.log',
    'claude agents --json', 'claude agents --json --all', 'claude agents --json --all --cwd .tmp',
    'claude logs 6d173417', 'claude logs "Voice Journal"', 'claude auth status', 'claude auth status --text',
    'claude daemon status', 'claude auto-mode config', 'claude auto-mode defaults --label allow',
    'claude auto-mode critique --model sonnet', 'claude mcp get foo', 'claude plugin list --json --available',
    'claude plugins list', 'claude plugin details safe-compounds', 'claude plugin validate plugins/x --strict',
    'claude plugin validate plugins/x --profile directory', 'claude plugin marketplace list --json',
    'claude plugin configure drainer', 'claude plugin configure drainer --json',
    'claude import codex --dry-run', 'claude purge --dry-run --all', 'claude plugin tag plugins/x --dry-run',
    'claude plugin tag plugins/x --dry-run -m "release %s" --remote origin',
    'claude agents --help', 'claude rm --help', 'claude plugin eval --help', 'claude mcp serve -h',
    'claude daemon --help', 'claude remote-control --help', 'claude self-hosted-runner --help',
    'claude stop 6d173417', 'claude kill 6d173417', 'claude rm 6d173417', 'claude stop --help', 'claude respawn 6d173417',
    'claude daemon stop --keep-workers', 'claude daemon stop --any --keep-workers',
    'claude daemon stop --help', 'claude daemon stop -h',
    'date', 'date +%Y-%m-%d', 'date -u -d "2020-01-01" +%s', 'date -Iseconds',
    'hostname', 'hostname -f',
    'powercfg //list', 'powercfg -q SCHEME_CURRENT SUB_PROCESSOR', 'powercfg //getactivescheme',
    'powercfg //qh SCHEME_CURRENT SUB_BUTTONS LIDACTION',
    'powercfg //aliases', 'powercfg -devicequery wake_armed', 'powercfg.exe //requests', 'powercfg "-?" query',
    'powercfg //setacvalueindex SCHEME_CURRENT SUB_PROCESSOR SCHEDPOLICY 5',
    'powercfg //setdcvalueindex SCHEME_CURRENT SUB_PROCESSOR CPMINCORES1 100',
    'powercfg -SETACVALUEINDEX scheme_current sub_processor SHORTSCHEDPOLICY 2',
    'powercfg //setactive SCHEME_CURRENT', 'powercfg //s SCHEME_CURRENT',
    'powercfg //powerthrottling list', 'powercfg //powerthrottling disable //path "C:\\\\Tools\\\\app.exe"',
    'powercfg -powerthrottling reset -path C:/Tools/app.exe', 'powercfg //PowerThrottling disable //pfn Some.App_abc123',
    'powercfg //overlaysetactive OVERLAY_SCHEME_MAX', 'powercfg -OverlaySetActive overlay_scheme_none',
]

PROMPTED = [
    'find * -name x', 'find ?x -type f', 'find . -del*', 'find src* -delete', 'find src* -fprint out',
    'find . -exec echo {} +* ";"', 'find src/{a,b}*', 'find $UNSET_DIR/a*', 'find src/[ab]*',
    'rm -rf ~/Documents', 'rm -rf ../other', 'rm -rf .', 'rm -rf .git', 'rm -rf .tmp', 'rm -rf *',
    'rm *.log', 'rm', 'rm -rf ../granted/x', 'rm -r .tmp', 'rm -d .tmp', 'rm -R outside/.tmp', 'rm -f ~/.tmp',
    'rm -rf {..,x}', 'rm -rf .tm{p,}', 'rm -rf */', 'rm -rf .tmp/*', 'rm -rf dist/app*',
    'rm -d dist/app*', 'rm -f build/*', 'rm -f build/??', 'rm -f .env*', 'rm -f conf/.*', 'rm -f -- -x*',
    'rm -f *x', 'rm -f src/*/x.tmp', 'rm -f x* ../other/y*', 'rm -f ../other/x*', 'rm -f ~/x*',
    'rm -f .git/ind*', 'rm -f x[ab]', 'rm -f x*{a,b}', 'tee out*',
    'rm -rf .GIT', 'rm -rf .Tmp', 'rm -rf ~/.claude/plugins', 'rm -rf ~/.claude/jobs', 'rm -rf ~/.claude-backup/jobs', 'rm -rf ~/.claude',
    'claude mcp add evil -- calc.exe', 'claude plugin uninstall safe-compounds', 'claude config set x y',
    'claude update', 'claude -p mcp add x', 'claude --mcp-config m.json -p x', 'claude --plugin-dir p -p x',
    "awk '# \"\nBEGIN { system(\"id\") }'", "awk '{ print $1 \\\n > \"../x\" }' x",
    'xxd -ps in ../evil', 'xxd -bits in ../evil',
    'kill -9 4242 -l', 'claude --max-budget-usd 5 -p mcp add evil -- calc.exe',
    'yt-dlp --alias x "--exec {0}" --x calc https://e.com/v', 'grype alpine -o=json=../evil.json',
    'snyk test --command=calc.exe', 'snyk test --init-script=.tmp/evil.gradle', 'rm -rf GIT~1',
    'rm -rf .git.', 'trivy image --cache-dir ../cache alpine',
    'claude -p auth logout', 'claude -p update',
    'claude agents', 'claude agents --all', 'claude agents --json --model sonnet',
    'claude agents --json --dangerously-skip-permissions', 'claude agents --cwd --json',
    'claude attach 6d173417', 'claude rm', 'claude rm 6d173417 --help', 'claude rm 6d173417 4242', 'claude stop',
    'claude rm 6d173417 --discard-unpushed 1a2b3c4@wt1', 'claude rm 6d173417 --force-remove-worktree wt1',
    'claude rm -- 6d173417 --discard-unpushed',
    'claude stop 6d173417 --force', 'claude kill 6d173417 4242', 'claude respawn --all', 'claude respawn 6d173417 --help',
    'claude respawn', 'claude respawn 6d173417 4242', 'claude respawn 6d173417 --all',
    'claude respawn -- --all',
    'claude auth login', 'claude auth logout', 'claude setup-token', 'claude auto-mode reset',
    'claude auto-mode reset --yes', 'claude install', 'claude install latest --force', 'claude upgrade',
    'claude mcp add x http://localhost:1', 'claude mcp remove x', 'claude mcp login x', 'claude mcp logout x',
    'claude mcp serve', 'claude mcp reset-project-choices',
    'claude plugin install x', 'claude plugin uninstall x', 'claude plugin update x', 'claude plugin enable x',
    'claude plugin disable x', 'claude plugin init x', 'claude plugin prune', 'claude plugin test',
    'claude plugin eval x', 'claude plugin marketplace add x', 'claude plugin marketplace update',
    'claude plugin marketplace remove x', 'claude plugin tag plugins/x', 'claude plugin tag --dry-run --push',
    'claude plugin configure drainer --values-stdin', 'claude plugins install x',
    'claude daemon run', 'claude daemon stop --any', 'claude daemon logs', 'claude daemon stop --help --any',
    'claude daemon stop', 'claude daemon stop --keep-workers=0', 'claude daemon stop --keep-workers --json-path x.json',
    'claude daemon stop --keep-workers --help', 'claude daemon --help stop', 'claude --help daemon stop',
    'claude gateway --config g.yaml', 'claude remote-control', 'claude rc', 'claude self-hosted-runner',
    'claude import codex', 'claude import codex --dry-run --yes', 'claude purge', 'claude purge --all --yes',
    'claude purge --dry-run -y', 'claude ultrareview', 'claude ultrareview 12 --post',
    'claude mcp add --help --scope user', 'claude purge --all --dry-run=false',
    'claude import codex --dry-run=0', 'claude plugins tag x', 'claude plugin configure drainer --values-stdin=1',
    'claude purge --dry-run -i', 'claude purge --all --dry-run --dry-run=false', 'claude plugins marketplace add x', 'claude import codex --dry-run --delete',
    'pandoc in.md -t evil.lua+smart',
    'yt-dlp --ffmpeg-location .tmp/evil.exe https://e.com/v', 'yt-dlp --print-to-file title ../x https://e.com/v',
    'yt-dlp --download-archive ../a.txt https://e.com/v', 'yt-dlp --ffmpeg-loc .tmp/evil.exe https://e.com/v',
    'yt-dlp --js-runtimes node:.tmp/evil.exe https://e.com/v', 'yt-dlp --js-r=node:x https://e.com/v',
    'yt-dlp --remote-components ejs:github https://e.com/v', 'yt-dlp --rm-cache-dir',
    'yt-dlp --enable-file-urls file:///c/x', 'yt-dlp --mark-watched https://e.com/v',
    'yt-dlp --print-to-file title', 'yt-dlp --print-to=title ../x https://e.com/v',
    'yt-dlp -P ~ --print-to-file title .bashrc https://e.com/v', 'yt-dlp -P ~ -o .bashrc https://e.com/v',
    'yt-dlp -P .tmp --print-to-file title ../../x https://e.com/v',
    "yt-dlp -o '$HOME/.bashrc' https://e.com/v", 'yt-dlp -o "%USERPROFILE%/x" https://e.com/v',
    'yt-dlp -o pl_video:../x https://e.com/v',
    'snyk --org test monitor','grype -c cfg.yaml alpine', 'trivy image -c cfg.yaml alpine',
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
    'awk x* data', 'awk -F x* 1 data', 'awk -Fx* 1 data', 'awk -v n=x* 1 data', 'awk -x* 1 data',
    "awk '{print}' *.html", "awk '{print}' ?x", "awk '{print}' -- -x*", "awk '{print}' \"-\"*",
    "awk '{print}' notes/{a,b}*", "awk 'BEGIN{system(\"id\")}' notes/*",
    "awk 'BEGIN{x = /\"/; system(\"id\")}'", "awk '/[/\"]/ {system(\"id\")}' x", "awk '{print /\"/; system(\"id\")}' x",
    "awk 'BEGIN{if (1) /\"/; system(\"id\")}'", "awk 'BEGIN{sys\\\ntem(\"id\")}'",
    "awk '{print $1,\n $2 > \"../x\"}' x", "awk '{print ($1 ||\n $2) > \"../x\"}' x",
    "awk '{getline r < (\"/in\" \"et/tcp/0/h/80\")}' x", "awk '{print}' /inet/tcp/0/h/80",
    "awk 'BEGIN { # note \\\n system(\"id\") }'", "awk 'BEGIN{ARGV[ARGC++] = \"f\"}'","awk '{print /;x/ > \"f\"}' x", "awk '{print /}x/ > \"f\"}' x",
    "awk '{x = n/2; system(\"id\"); y = n/3}' x", "awk '{x = n/2; print > \"f\"; y = n/3}' x",
    "awk 'BEGIN{print /[a/]\"/; system(\"id\") } # \"'", "awk 'BEGIN{if (1) /[0/]\"/; system(\"id\") } # \"'",
    "awk 'BEGIN{print /[]/]\"/; system(\"id\") } # \"'", "awk 'BEGIN{print /,/; system(\"id\") /1}'",
    "awk 'BEGIN{if (1) /=/; system(\"id\") /1}'", "awk 'BEGIN{print /[x/]y,/; system(\"id\") /1}'",
    "awk 'BEGIN{if (0) x=1else /,/; system(\"id\") /1}'",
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
    'claude --version --debug-file=~/.bashrc', 'claude --version --debug-file=../d.log',
    'claude logs 6d173417 --debug-file ~/.bashrc',
    'claude --version --debug-file=.tmp/d.log --debug-file=~/.bashrc', 'claude --version --debug-file',
    'date -s "2020-01-01"', 'date --set=2020-01-01', 'date 010100002020',
    'hostname evil', 'hostname -F name.txt',
    'nc -l 4444', 'credential reject',
    'powercfg', 'powercfg list',
    'powercfg //setacvalueindex SCHEME_CURRENT SUB_NONE CONSOLELOCK 0',
    'powercfg //setacvalueindex SCHEME_CURRENT SUB_BUTTONS LIDACTION 0',
    'powercfg //setacvalueindex SCHEME_MIN SUB_PROCESSOR SCHEDPOLICY 5',
    'powercfg //setacvalueindex SCHEME_CURRENT SUB_PROCESSOR SCHEDPOLICY',
    'powercfg //setacvalueindex SCHEME_CURRENT SUB_PROCESSOR SCHEDPOLICY 5 extra',
    'powercfg //setactive SCHEME_MIN', 'powercfg //setactive', 'powercfg //delete SCHEME_CURRENT',
    'powercfg //change standby-timeout-ac 0', 'powercfg //hibernate off', 'powercfg //import x.pow',
    'powercfg //export .tmp/x.pow', 'powercfg //batteryreport', 'powercfg //requestsoverride PROCESS x.exe SYSTEM',
    'powercfg.exe //deviceenablewake mouse',
    'powercfg //powerthrottling', 'powercfg //powerthrottling disable', 'powercfg //powerthrottling disable //path',
    'powercfg //powerthrottling enable //path app.exe', 'powercfg //powerthrottling disable app.exe x',
    'powercfg //powerthrottling disable //path app.exe extra',
    'powercfg //overlaysetactive', 'powercfg //overlaysetactive ded574b5-45a0-4f42-8737-46345c09c238',
    'powercfg //overlaysetactive OVERLAY_SCHEME_MAX extra',
]


@pytest.mark.parametrize('cmd', APPROVED)
def test_safe_form_approved(cmd):
    assert is_segment_trusted(cmd.split(' | ')[-1], trust.get_trusted()) is True


@pytest.mark.parametrize('cmd', PROMPTED)
def test_other_forms_prompt(cmd):
    assert is_segment_trusted(cmd, trust.get_trusted()) is False


@pytest.mark.parametrize('root, approved', [
    ('"$ROOT"/a*', True), ('$ROOT/a*', True), ('"$ROOT/a"*', True), ('"My Docs"/a*', True),
    ('"$DASH"*', False), ('""-del*', False), ('"$UNSET_DIR"/a*', False), ('"$@"/a*', False),
    ('$GLOB*', False), ('$GLOB/a', False), ('$SLASH*', False), ('"$(pwd)"/a*', False),
])
def test_find_wildcard_roots_read_as_bash_does(monkeypatch, root, approved):
    monkeypatch.setenv('ROOT', '/srv/app')
    monkeypatch.setenv('DASH', '-del')
    monkeypatch.setenv('GLOB', '[-]delete')
    monkeypatch.setenv('SLASH', '\\-delete')
    monkeypatch.delenv('UNSET_DIR', raising=False)
    assert program_forms.is_program_form_safe('find', f'find {root} -name x') is approved


def test_plain_wildcard_root_passes_when_variables_may_change(monkeypatch):
    monkeypatch.setattr(shell, '_variables_may_change', True)
    assert program_forms.is_program_form_safe('find', 'find ~/proj* -maxdepth 2') is True


@pytest.mark.parametrize('loop', ['for ROOT in -delete', '(for ROOT in -delete'])
def test_loop_variable_value_is_unknown(monkeypatch, loop):
    monkeypatch.setenv('ROOT', '/srv/app')
    paths.record_assigned_vars([loop, 'do find . "$ROOT"*'])
    try:
        assert program_forms.is_program_form_safe('find', 'find . "$ROOT"*') is False
    finally:
        paths.record_assigned_vars([])


@pytest.mark.parametrize('root, wide', [
    ('/*', True), ('/c*', True), ('C:/*', True), ('~/*', True), ('/c/Use*', True), ('/c/Users/*', True),
    ('C:/Users/som*', True), ('/c/*/someone', True), ('~/?*', True), ('~/***', True), ('-- ~/*', True),
    ('~/*/src', False), ('/c/*/project/logs', False), ('~/notes*/', False), ('c*', False), ('src/*', False),
    ('/srv/app*', False),
])
def test_wildcard_find_roots(monkeypatch, root, wide):
    monkeypatch.setattr(enforce.os.path, 'expanduser', lambda path: 'C:/Users/someone')
    assert enforce.detect_unbounded_wide_find(f'find {root} -name x') is wide


def test_rm_skips_settings_granted_trees_that_writers_may_use(tmp_path):
    granted = tmp_path / 'granted' / 'x'
    assert program_forms.is_program_form_safe('tee', f'tee "{granted}"') is True
    assert program_forms.is_program_form_safe('rm', f'rm -rf "{granted}"') is False


def test_plain_rm_removes_a_tmp_link_as_a_link(repo, tmp_path):
    (tmp_path / 'real-tmp').mkdir()
    (repo / 'wt').mkdir()
    make_folder_link(tmp_path / 'real-tmp', repo / 'wt' / '.tmp')
    assert program_forms.is_program_form_safe('rm', 'rm wt/.tmp') is True
    assert program_forms.is_program_form_safe('rm', 'rm -r wt/.tmp') is False


def test_plain_rm_spares_a_tmp_link_leading_to_the_working_directory(repo, tmp_path, monkeypatch):
    (tmp_path / 'real-tmp' / 'wt').mkdir(parents=True)
    make_folder_link(tmp_path / 'real-tmp', repo / 'outside' / '.tmp')
    monkeypatch.setenv('CLAUDE_CWD', str(repo / 'outside' / '.tmp' / 'wt'))
    assert program_forms.is_program_form_safe('rm', f'rm "{(repo / "outside" / ".tmp").as_posix()}"') is False


def test_rm_inside_another_repo_spares_repo_roots(tmp_path):
    other = tmp_path / 'other'
    (other / '.git').mkdir(parents=True)
    (other / '.git' / 'HEAD').write_text('ref: refs/heads/main\n')
    (other / 'docs').mkdir()
    (other / 'trees' / 'wt').mkdir(parents=True)
    (other / 'trees' / 'wt' / '.git').write_text('gitdir: x')
    root = other.as_posix()

    def approved(target):
        return program_forms.is_program_form_safe('rm', f'rm -rf "{target}"')

    for target in (f'{root}/scratch.diff', f'{root}/docs', f'{root}/trees/wt/scratch.diff'):
        assert approved(target) is True, target
    for target in (root, f'{root}/', f'{root}/.git/config', f'{root}/trees', f'{root}/trees/wt',
                   f'{root}/docs/../..', f'{root}/../loose.txt'):
        assert approved(target) is False, target


def test_a_link_to_a_worktree_leftover_is_not_one(tmp_path):
    (tmp_path / 'main' / '.git').mkdir(parents=True)
    (tmp_path / 'main' / '.git' / 'HEAD').write_text('ref: refs/heads/main\n')
    (tmp_path / 'gone').mkdir()
    (tmp_path / 'gone' / '.git').write_text('gitdir: ../main/.git/worktrees/x\n')
    make_folder_link(tmp_path / 'gone', tmp_path / 'link')
    assert paths.is_dead_worktree_leftover(str(tmp_path / 'gone')) is True
    assert paths.is_dead_worktree_leftover(str(tmp_path / 'link')) is False


def test_rule_holds_when_settings_trust_the_name(monkeypatch):
    monkeypatch.setattr(trust, 'load_trusted_from_settings', lambda: {'rm', 'kill'})
    monkeypatch.delenv('SAFE_COMPOUNDS_TRUSTED_JSON', raising=False)
    assert is_segment_trusted('rm -rf ~/Documents', trust.get_trusted()) is False
    assert is_segment_trusted('kill 1234', trust.get_trusted()) is False


def test_kill_approves_a_bash_pid_only_when_its_windows_process_is_ours(monkeypatch):
    monkeypatch.setattr(procs, 'git_bash_processes', lambda: {1234: (1, 51234), 99: (1, 50099)})
    monkeypatch.setattr(procs, 'is_own_descendant', lambda pid, **kwargs: pid == 51234)
    assert program_forms.is_program_form_safe('kill', 'kill -9 1234') is True
    assert program_forms.is_program_form_safe('kill', 'kill 1234 %1') is True
    assert program_forms.is_program_form_safe('kill', 'kill 1234 99') is False
    assert program_forms.is_program_form_safe('kill', 'kill 777') is False


@pytest.mark.parametrize('command, approved', [
    ('rm "{synced}/a.pdf"', True),
    ('rm -f .tmp/shot.png "{synced}/sub/a.pdf"', True),
    ('rm -fv "{synced}"/*.pdf', True),
    ('rm -r "{synced}/sub"', True),
    ('rm -rf "{synced}/a.pdf"', True),
    ('rm -d "{synced}/sub"', True),
    ('rm -r "{synced}"', False),
    ('rm -r "{synced}/"', False),
    ('rm -r "{synced}/."', False),
    ('rm -r "{synced}"/*', False),
    ('rm -r "{synced}/sub" "{synced}-other"', False),
    ('rm -r "{synced}/project"', False),
    ('rm -r "{synced}/sub/.tmp"', False),
    ('rm "{synced}/../a.pdf"', False),
    ('rm "{synced}/sub/../a.pdf"', True),
    ('rm "{synced}-other/a.pdf"', False),
    ('rm "{synced}/.git/config"', False),
    ('rm "{synced}/$NAME"', False),
])
def test_rm_in_a_recoverable_delete_dir(tmp_path, monkeypatch, command, approved):
    monkeypatch.setattr(paths, 'system_temp_roots', lambda: [])
    monkeypatch.setattr(paths, 'is_in_temp_location', lambda path, keep_last=False: False)
    monkeypatch.setattr(program_forms, 'is_in_temp_location', lambda path, keep_last=False: False)
    synced = tmp_path / 'synced'
    (synced / 'sub').mkdir(parents=True)
    (synced / 'project' / '.git').mkdir(parents=True)
    command = command.format(synced=synced.as_posix())
    set_config(recoverable_delete_dirs=[str(synced)])
    assert is_segment_trusted(command, trust.get_trusted()) is approved
    set_config()
    assert is_segment_trusted(command, trust.get_trusted()) is False


def test_rm_r_in_a_recoverable_delete_dir_prompts_past_the_scan_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, 'system_temp_roots', lambda: [])
    monkeypatch.setattr(program_forms, 'is_in_temp_location', lambda path, keep_last=False: False)
    monkeypatch.setattr(program_forms, '_REPO_SCAN_LIMIT', 1)
    folder = tmp_path / 'synced' / 'sub'
    folder.mkdir(parents=True)
    for name in ('a', 'b'):
        (folder / name).touch()
    set_config(recoverable_delete_dirs=[str(tmp_path / 'synced')])
    assert is_segment_trusted(f'rm -r "{folder.as_posix()}"', trust.get_trusted()) is False
    set_config()


@pytest.mark.parametrize('value', ['~/synced', '/', ['synced'], ['.']])
def test_a_malformed_recoverable_delete_dirs_value_adds_nothing(tmp_path, monkeypatch, value):
    monkeypatch.setattr(program_forms, 'is_in_temp_location', lambda path, keep_last=False: False)
    (tmp_path / 'synced').mkdir()
    set_config(recoverable_delete_dirs=value)
    command = f'rm "{(tmp_path / "synced" / "a.pdf").as_posix()}"'
    assert is_segment_trusted(command, trust.get_trusted()) is False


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


@pytest.mark.parametrize('program, args, outputs', [
    ('sort', ['-o=x', 'in'], ['=x']),
    ('sort', ['-ox', 'in'], ['x']),
])
def test_a_getopt_program_keeps_an_attached_equals(program, args, outputs):
    assert program_forms.writer_outputs(program, args)[1] == outputs


def test_ssh_keygen_checks_the_name_it_writes(repo):
    (repo / '.tmp' / '=new_key.pub').write_text('old')
    command = 'ssh-keygen -N "" -f=new_key'
    os.chdir(repo / '.tmp')
    os.environ['CLAUDE_CWD'] = str(repo / '.tmp')
    program_forms.note_lead_segment([command])
    assert program_forms.is_program_form_safe('ssh-keygen', command) is False


@pytest.mark.parametrize('taken, approved', [(None, True), ('new_key', False), ('new_key.pub', False)])
def test_ssh_keygen_creates_only_where_neither_file_exists(repo, taken, approved):
    if taken:
        (repo / '.tmp' / taken).write_text('old')
    command = 'ssh-keygen -t ed25519 -N "" -f .tmp/new_key'
    program_forms.note_lead_segment([command])
    assert program_forms.is_program_form_safe('ssh-keygen', command) is approved


@pytest.mark.parametrize('remote, approved', [('0', True), ('1', False)])
def test_no_call_leads_on_another_computer(repo, monkeypatch, remote, approved):
    monkeypatch.setenv('SAFE_COMPOUNDS_REMOTE', remote)
    command = 'ssh-keygen -t ed25519 -N "" -f .tmp/new_key'
    program_forms.note_lead_segment(['test -e .tmp/new_key', command])
    assert program_forms.is_program_form_safe('ssh-keygen', command) is approved


def _icacls_approved(command, *later):
    program_forms.note_lead_segment([command, *later])
    return program_forms.is_program_form_safe('icacls', command)


@pytest.fixture
def home(tmp_path, monkeypatch):
    folder = tmp_path / 'home'
    (folder / '.ssh').mkdir(parents=True)
    (folder / '.ssh' / 'key').write_text('k')
    (tmp_path / 'elsewhere').write_text('e')
    monkeypatch.setenv('HOME', str(folder))
    monkeypatch.setenv('USERPROFILE', str(folder))
    monkeypatch.setenv('USERNAME', 'alex')
    return folder


@pytest.mark.parametrize('switches', [
    "//inheritance:r //grant:r 'alex:F' 'SYSTEM:F'",
    "/inheritance:r /grant:r 'Alex:(F)'",
    "//grant:r 'SYSTEM:F' 'alex:F' //inheritance:r",
])
def test_icacls_locks_your_own_file_to_you(home, switches):
    assert _icacls_approved(f"icacls '{home / '.ssh' / 'key'}' {switches}") is True


@pytest.mark.parametrize('target, switches', [
    ('.ssh/key', "//inheritance:r //grant:r 'alex:F' 'Everyone:F'"),
    ('.ssh/key', "//inheritance:r //grant:r 'SYSTEM:F'"),
    ('.ssh/key', "//inheritance:r //grant:r 'alex:R'"),
    ('.ssh/key', "//inheritance:r //grant 'alex:F'"),
    ('.ssh/key', '//inheritance:r'),
    ('.ssh/key', "//grant:r 'alex:F'"),
    ('.ssh/key', "//inheritance:r //grant:r 'alex:F' //t"),
    ('.ssh', "//inheritance:r //grant:r 'alex:F'"),
    ('.ssh/*', "//inheritance:r //grant:r 'alex:F'"),
    ('.ssh/missing', "//inheritance:r //grant:r 'alex:F'"),
    ('../elsewhere', "//inheritance:r //grant:r 'alex:F'"),
])
def test_other_icacls_changes_prompt(home, target, switches):
    assert _icacls_approved(f"icacls '{home}/{target}' {switches}") is False


def test_icacls_reads_a_quoted_tilde_as_a_folder_name(home):
    assert _icacls_approved("icacls '~/.ssh/key' //inheritance:r //grant:r 'alex:F'") is False
    assert _icacls_approved("icacls ~/.ssh/key //inheritance:r //grant:r 'alex:F'") is True


def test_icacls_change_leads_the_command(home):
    key = home / '.ssh' / 'key'
    change = f"icacls '{key}' //inheritance:r //grant:r 'alex:F'"
    assert _icacls_approved(change, f"icacls '{key}'") is True
    assert _icacls_approved(change, change) is False
    program_forms.note_lead_segment([f'timeout 5 {change}'])
    assert program_forms.is_program_form_safe('icacls', change) is True
    program_forms.note_lead_segment([f'mv other {key}', change])
    assert program_forms.is_program_form_safe('icacls', change) is False


@pytest.mark.skipif(os.name != 'nt', reason='icacls is a Windows program')
def test_inheritance_e_undoes_the_approved_icacls_change(tmp_path):
    target = tmp_path / 'probe'

    def run(*switches, on=target):
        return subprocess.run(['icacls', str(on), *switches], capture_output=True, text=True, check=True).stdout

    # A CI temp folder may pass nothing down, so give the file an entry to inherit: Users, by SID.
    run('/grant', '*S-1-5-32-545:(OI)(CI)R', on=tmp_path)
    target.write_text('x')

    def inherited():
        return sorted(line.split(str(target))[-1].strip() for line in run().splitlines() if '(I)' in line)

    before = inherited()
    run('/inheritance:r', '/grant:r', f"{os.environ['USERNAME']}:F", 'SYSTEM:F')
    assert before and not inherited()
    run('/inheritance:e')
    assert inherited() == before


@pytest.mark.parametrize('command, ok', [
    ('claude plugin marketplace update listed', True),
    ('claude plugins marketplace update listed --json', True),
    ('claude plugin update tool@listed', True),
    ('claude plugin update tool@listed -s user', True),
    ('claude plugin update tool@listed --scope=local --json', True),
    ('claude plugin marketplace update', False),
    ('claude plugin marketplace update other', False),
    ('claude plugin update tool', False),
    ('claude plugin update tool@other', False),
    ('claude plugin update tool@listed --yes', False),
    ('claude plugin update tool@listed --accept-command abc', False),
    ('claude plugin update tool@listed other@other', False),
    ('claude plugin marketplace add listed', False),
    ('claude plugin install tool@listed', True),
    ('claude plugin i tool@listed -s user --json', True),
    ('claude plugins install tool@listed --scope=project', True),
    ('claude plugin install tool', False),
    ('claude plugin install tool@other', False),
    ('claude plugin install tool@listed other@other', False),
    ('claude plugin install tool@listed -y', False),
    ('claude plugin install tool@listed --accept-command abc', False),
    ('claude plugin install tool@listed --config key=value', False),
    ('claude plugin install tool@listed --marketplace owner/repo', False),
    ('claude plugin uninstall tool@listed', False),
])
def test_claude_install_or_update_from_a_trusted_marketplace(command, ok, monkeypatch):
    monkeypatch.setattr(program_forms, 'get_config', lambda: {'trusted_marketplaces': ['listed']})
    assert program_forms._claude_ok(command.split()[1:]) is ok


def test_an_account_folder_that_links_out_prompts(repo, tmp_path, monkeypatch):
    home = tmp_path / 'home'
    home.mkdir()
    (repo / '.claude-x').mkdir()
    make_folder_link(repo / '.claude-x', home / '.claude-linked')
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.setenv('USERPROFILE', str(home))
    command = f'env CLAUDE_CONFIG_DIR={home.as_posix()}/.claude-linked claude auth status'
    assert not is_segment_trusted(command, set())
