"""Tests for bg_session.remove_session (which `claude rm` refusals are answered, and what a kept worktree
reports) and bg_session.outside_worktree (a brief leaves the worktree the close deletes).

`claude`, `gh` and the job record are stubbed; git runs for real in a throwaway repo.
Run directly: python plugins/session-mgr/tests/test_remove_session.py
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "skills", "resume-sessions", "scripts"))
import bg_session  # noqa: E402

SHORT = "1a2b3c4d"
COMMIT = "c" * 40
OFFER = f"{COMMIT}@0123abcd"
REFUSAL = f"kept {SHORT}\n  1 unpushed commit\n  claude rm {SHORT} --discard-unpushed {OFFER}"
ACCOUNT = "D:/other-account"
failures = []


def check(name, condition, detail=""):
    print(f"  {'PASS' if condition else 'FAIL'}: {name}" + (f" - {detail}" if detail and not condition else ""))
    if not condition:
        failures.append(name)


def remove(refusal=None, merged_head=None, dirty="", deletes=True, record="worktreePath"):
    """remove_session on a throwaway folder with every command stubbed. `refusal` is what a plain
    `claude rm` answers (None = it succeeds), `merged_head` the head commit of the merged PR gh finds,
    `deletes` whether a successful `claude rm` deletes the folder, `record` the job record's key naming
    the worktree (None = no readable record). Returns (reason, the claude commands run, each with its
    account)."""
    worktree, calls = tempfile.mkdtemp(), []

    def fake_run(args, timeout, **kw):
        out, code = "", 0
        if args[0] == "git":
            out = f"{worktree}\nD:/main/.git/worktrees/x\nD:/main/.git\n" if "rev-parse" in args else dirty
        elif args[0] == "gh":
            out = f'[{{"headRefOid": "{merged_head}"}}]' if merged_head else "[]"
        else:
            calls.append((args[1:], kw["env"].get("CLAUDE_CONFIG_DIR")))
            if args[1] == "rm" and refusal and "--discard-unpushed" not in args:
                out, code = refusal, 1
            elif args[1] == "rm" and deletes:
                os.rmdir(worktree)
        return subprocess.CompletedProcess(args, code, out, "")

    saved, saved_account = (bg_session.run_subprocess_bounded, bg_session.find_job), os.environ.get("CLAUDE_CONFIG_DIR")
    bg_session.run_subprocess_bounded = fake_run
    bg_session.find_job = lambda short: (ACCOUNT, {record: worktree}) if record else (False, None)
    os.environ["CLAUDE_CONFIG_DIR"] = "D:/inherited-account"
    try:
        return bg_session.remove_session(SHORT), calls
    finally:
        bg_session.run_subprocess_bounded, bg_session.find_job = saved
        os.environ.pop("CLAUDE_CONFIG_DIR")
        if saved_account is not None:
            os.environ["CLAUDE_CONFIG_DIR"] = saved_account


def test_remove_session():
    print("test: remove_session")
    rm = (["rm", SHORT], ACCOUNT)
    discard = (["rm", SHORT, "--discard-unpushed", OFFER], ACCOUNT)
    stop = (["stop", SHORT], ACCOUNT)
    got = remove()
    check("a clean removal runs once, on the job's account", got == (None, [rm]), got)
    got = remove(REFUSAL, merged_head=COMMIT)
    check("commits a merged PR holds are discarded", got == (None, [rm, discard]), got)
    got = remove(REFUSAL.replace(OFFER, f"\x1b[36m{OFFER}\x1b[39m"), merged_head=COMMIT)
    check("a colored refusal reads the same", got == (None, [rm, discard]), got)
    got = remove(REFUSAL, merged_head=COMMIT, record="cwd")
    check("a session launched inside the worktree too", got == (None, [rm, discard]), got)
    got = remove(record=None)
    check("with no readable record, the inherited account", got == (None, [(["rm", SHORT], "D:/inherited-account")]), got)
    for name, kw in {"no merged PR holds them": {}, "the merged PR has another head": {"merged_head": "d" * 40},
                     "the worktree has uncommitted work": {"merged_head": COMMIT, "dirty": " M x"}}.items():
        got = remove(REFUSAL, **kw)
        check(f"stopped, with the refusal, when {name}", got == (REFUSAL, [rm, stop]), got)
    reason, _ = remove(deletes=False)
    check("a folder that survives a success is reported", "still there" in (reason or ""), reason)


def git(*args):
    subprocess.run(["git", *args], check=True, capture_output=True)


def test_outside_worktree():
    print("test: outside_worktree")
    main = os.path.realpath(tempfile.mkdtemp())
    tree = os.path.join(main, ".claude", "worktrees", "job")
    git("init", main)
    git("-C", main, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "--allow-empty", "-m", "x")
    git("-C", main, "worktree", "add", tree)
    os.makedirs(os.path.join(tree, ".tmp"))
    brief = os.path.join(tree, ".tmp", "handoff-x.md")
    with open(brief, "w", encoding="utf-8") as f:
        f.write("Do the work")
    copy = bg_session.outside_worktree(brief)
    check("the copy is in the main checkout",
          bg_session._norm(copy) == bg_session._norm(os.path.join(main, ".tmp", "job", "handoff-x.md")), copy)
    with open(copy, encoding="utf-8") as f:
        check("with the brief's text", f.read() == "Do the work")
    check("a brief in the main checkout is used as it is", bg_session.outside_worktree(copy) == copy)
    loose = os.path.join(tempfile.mkdtemp(), "handoff.md")
    with open(loose, "w", encoding="utf-8"):
        pass
    check("a brief outside any repo is used as it is", bg_session.outside_worktree(loose) == loose)


if __name__ == "__main__":
    test_remove_session()
    test_outside_worktree()
    print()
    if failures:
        print(f"{len(failures)} FAILED: {failures}")
        sys.exit(1)
    print("all tests passed")
