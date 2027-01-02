"""Runs an example command through a hook, for the characterization test and tools/taken_back.py."""
import json
import os
import subprocess
import sys

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
HOOK = os.path.join(os.path.dirname(TESTS_DIR), "hook.py")


def run_hook(payload, cwd_path, learned_path, home_path, hook=HOOK):
    """The decision `hook` gives a payload from `setup_case`.

    Hermetic: the AI is off, the config is fixtures/config.json, the home folder is the case's own, so the trusted set
    is the hook's base set, and everything it records goes beside `learned_path`."""
    env = dict(os.environ)
    env["CLAUDE_CWD"] = cwd_path
    for name in ("DISABLE_AI", "NO_LAUNCH", "NO_FLAG_LOOKUP", "NO_ASK"):
        env[f"SAFE_COMPOUNDS_{name}"] = "1"
    env["SAFE_COMPOUNDS_CONFIG_JSON"] = os.path.join(TESTS_DIR, "fixtures", "config.json")
    env["SAFE_COMPOUNDS_LEARNED_JSON"] = learned_path
    env["SAFE_COMPOUNDS_JOURNAL"] = learned_path + ".journal"
    env["SAFE_COMPOUNDS_WORKTREES"] = learned_path + ".worktrees"
    env["SAFE_COMPOUNDS_LOG"] = learned_path + ".log"
    env["SAFE_COMPOUNDS_TRANSCRIPT_APPROVALS"] = learned_path + ".approvals"
    # os.path.expanduser('~') must resolve to the case's {HOME} fixture dir
    # (not this machine's real home), or checks like is_path_within_claude_drainer
    # compare a {HOME}-rooted case path against the wrong base and never match.
    env["HOME"] = home_path
    env["USERPROFILE"] = home_path
    # The fixtures themselves sit under this machine's temp dir, so the hook gets a
    # sibling dir as "system temp" to keep {CWD} and {HOME} outside it. This holds
    # where pytest's tmp_path is outside /tmp, which the hook always counts as temp.
    systmp_path = os.path.join(os.path.dirname(home_path), "systmp")
    env["TMPDIR"] = env["TEMP"] = env["TMP"] = systmp_path
    proc = subprocess.run(
        [sys.executable, hook],
        input=json.dumps(payload),
        capture_output=True, text=True, env=env, timeout=30,
    )
    return canonical(proc.stdout)


def canonical(stdout_text):
    """Reduce a hook's stdout to ALLOW / BLOCK / PROMPT.

    Accepts both the modern hookSpecificOutput schema and the legacy
    decision:approve/block schema so the same function scores both hooks.
    """
    text = (stdout_text or "").strip()
    if not text:
        return "PROMPT"
    try:
        obj = json.loads(text)
    except Exception:
        return "PROMPT"
    hso = obj.get("hookSpecificOutput")
    if isinstance(hso, dict):
        d = hso.get("permissionDecision")
        if d == "allow":
            return "ALLOW"
        if d == "deny":
            return "BLOCK"
        if d == "ask":
            return "PROMPT"
    if obj.get("decision") == "approve":
        return "ALLOW"
    if obj.get("decision") == "block":
        return "BLOCK"
    return "PROMPT"


def make_folder_link(target, link):
    """Link the folder `target` at `link`: a symlink, or a junction on a Windows
    account that can't make symlinks."""
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        if os.name != 'nt':
            raise
        import _winapi
        _winapi.CreateJunction(str(target), str(link))


def ensure_fixtures(root):
    """Create the git/plain/home fixture dirs under `root` and return them."""
    git_dir = os.path.join(root, "gitrepo")
    plain_dir = os.path.join(root, "plain")
    home_dir = os.path.join(root, "home")
    for d in (git_dir, plain_dir, home_dir):
        os.makedirs(d, exist_ok=True)
    os.makedirs(os.path.join(git_dir, ".git"), exist_ok=True)
    with open(os.path.join(git_dir, ".git", "HEAD"), "w", encoding="utf-8") as f:
        f.write("ref: refs/heads/main\n")
    os.makedirs(os.path.join(git_dir, ".tmp"), exist_ok=True)
    os.makedirs(os.path.join(plain_dir, ".tmp"), exist_ok=True)
    return git_dir, plain_dir, home_dir


def setup_case(root, case):
    """Materialize a case under `root`. Returns (cwd_path, payload dict)."""
    git_dir, plain_dir, home_dir = ensure_fixtures(root)
    cwd_path = git_dir if case.get("cwd", "git") == "git" else plain_dir
    systmp_dir = os.path.join(root, "systmp")
    os.makedirs(systmp_dir, exist_ok=True)

    for rel, content in (case.get("systmp_files") or {}).items():
        full = os.path.join(systmp_dir, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(content)

    for rel, content in (case.get("files") or {}).items():
        full = os.path.join(cwd_path, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(content)

    for rel, content in (case.get("home_files") or {}).items():
        full = os.path.join(home_dir, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(content)

    def resolve(value):
        return value.replace("{CWD}", cwd_path).replace("{HOME}", home_dir).replace("{SYSTMP}", systmp_dir)

    for rel, target in (case.get("links") or {}).items():
        target, link = os.path.normpath(resolve(target)), os.path.join(cwd_path, os.path.normpath(rel))
        os.makedirs(target, exist_ok=True)
        os.makedirs(os.path.dirname(link), exist_ok=True)
        make_folder_link(target, link)

    payload = {"tool_name": case["tool"], "tool_input": dict(case.get("tool_input") or {})}
    if "command" in case:
        payload["tool_input"]["command"] = resolve(case["command"])
    if "file_path" in case:
        payload["tool_input"]["file_path"] = resolve(case["file_path"])
    if "name" in case:
        payload["tool_input"]["name"] = case["name"]
    if "script" in case:
        payload["tool_input"]["script"] = case["script"]
    if "transcript" in case:
        payload["transcript_path"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures",
                                                  case["transcript"])
        payload["session_id"] = "corpus"
    return cwd_path, payload
