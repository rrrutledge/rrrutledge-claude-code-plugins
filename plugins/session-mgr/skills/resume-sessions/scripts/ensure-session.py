"""Launch a Claude session in the background (`claude --bg`) - the command-line front end of
bg_session.spawn_bg, for every caller that isn't Python importing it: a handoff from a worker or an
interactive session, a scheduled script's worker, a resume-on-completion.

Every session gets the same launch: Remote Control on (reachable from claude.ai/code and the phone),
manual permission mode, the same disallowed tools, a clean top-level identity, and a Claude
account (--account, below). Nothing opens a Windows Terminal tab.

Three ways to seed the session, all keeping the prose on disk so quotes and metacharacters never reach
the command line:
    --brief FILE        a handoff doc; the seed says "Resume from the handoff at FILE"
    --prompt-file FILE  a standing instructions file; the seed says "Your task instructions are in FILE",
                        led by --summary-file's one-line text when given
    --resume GUID       continue an existing session (full guid) with its history, in its own --cwd;
                        add --brief or --prompt-file to hand it a follow-up, or neither to just reopen it
A brief or prompt file in a linked worktree is launched from a copy in the main checkout's .tmp/, since
the launching session's close deletes its worktree (bg_session.outside_worktree). The receipt and wake
note below are written beside that copy.

Usage (via the Bash tool):
    python "<session-mgr>/skills/resume-sessions/scripts/ensure-session.py" --title "<short title>" \
        --cwd "<repo dir>" --brief "<repo dir>/.tmp/handoff-<slug>.md" --model sonnet
    python "<session-mgr>/skills/resume-sessions/scripts/ensure-session.py" --resume <session guid> \
        --cwd "<its cwd>"

--account NAME (fresh launches only) runs the session on the Claude account registered under NAME in
~/.claude/session-mgr/account-names.json, `{"NAME": "~/.claude-<name>"}`; `--account general` runs it on the
general account: the current one, or the main one while the current one is named. Left out, a launch from inside a session on a named account
stays there, since a handoff continues its work, unless --cwd is a checkout of the repo this plugin ships from:
work on the tooling is general whichever session starts it. A resume stays on the named account holding the session.
Taking a name out of the file makes its new work general, and its old sessions then resume on the general
account, moving their history there.

--worker-of <job folder> (fresh launches only) makes the session a worker of a coordinator: a copy of
the seed file with the worker contract appended is written into the job folder and used as the seed,
and the worker (short id, slug, result path) is registered in `<job folder>/job.json`. See the
coordinate-workers skill.

--resume-me (fresh --brief launches only) is for a launching session whose own next step waits on the
new session's work: it appends the instruction to resume the launching session (the command
schedule-resume.py prints, for $CLAUDE_CODE_SESSION_ID in the current directory) to the end of the
brief, so the launcher's last step is to close paused. It also writes a wake note beside the brief
(`<brief>.resume-note.md`) saying the launcher's wait is over, and the command hands that
note to the resume as --prompt-file, after its --report-file adds the report the launched session
wrote in its own working directory. A resume with a follow-up continues the launcher under a new
session id (its old id leaves the live-session registry) and queues the note as its first prompt;
a bare resume would wake it in place with nothing queued, so it would never learn why it woke.
When an earlier resume already has the launcher running under a new id, and that session has not paused, the
note goes to it as a message; once the delivery is verified, nothing is launched.
A --resume-me launch also records the wait (bg_session.record_wait), as does a --worker-of launch for its coordinator, so
find-orphans.py wakes the launcher if the new session never runs that command. See resume-on-completion.md.

Every fresh launch, whichever flag carries its instructions, gets the before-you-start section in its
brief or prompt file (bg_session.add_duplicate_check, which says where it sits relative to a resume
instruction or worker contract): check where the work stands, then compare it against the sessions
duplicate-sessions.md says it lists, minus the launching session (named as the parent), and settle any overlap by
duplicate-sessions.md.

--home COMPUTER with --home-python PATH (a resume only) name the computer the session is on, and the Python there.
Run where the session isn't, the command sends the resume to that computer over SSH, report included, and keeps
trying until it gets through (resume_requests.py). --answers ID ends the wait the session recorded under ID.

--work KEY with --note FILE (fresh launches only) names the work the session is for, such as one
investigation per command shape: when a running session already holds that work, it gets the note and
nothing starts. The receipt then names that session, and the exit code is 3. Otherwise the launch goes
ahead as usual and is recorded on the key (bg_session.ensure_session says how).

What the launching session does next is the launch's third answer, and a fresh launch from inside a
session records it (launch_marker.py) so the Stop hook can hold the session to it:
    (no flag)     the new session takes over: close this session now (the default)
    --resume-me   this session's next step waits on the new work: close paused (above)
    --keep-open   a side quest: this session carries on with its own work and stays open
The first two hand this session's work over, so they also record a handoff link to the new session
(bg_session.record_handoff): a drainer worker's item stays held by the new session while it runs.

A fresh launch needs --model and a name (--title, or the --summary-file text). A resume keeps the
session's own model, and the name typed on its launch, unless --model/--title override them, and keeps the worktree guard off
when the session's own launch turned it off.

Prints the new session's short id (the handle `claude attach/logs/stop` take) and full guid, and
writes the guid to `<FILE>.session` beside the brief or prompt file - the receipt peek.py reads.
Exit code 1 means nothing was launched; 3 means the work went to a running session (--work with --note).
"""
import argparse
import contextlib
import importlib.util
import os
import pathlib
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bg_session  # noqa: E402
from bg_session import (add_duplicate_check, ensure_session, outside_worktree, paused_record,  # noqa: E402
                        drop_waits, record_handoff, record_wait, session_name)
import launch_marker  # noqa: E402
import resume_requests  # noqa: E402
import worker_job  # noqa: E402

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
WORKER_DONE = os.path.join(SCRIPTS, "worker-done.py")

RESUME_ME_HEADING = "## When this is done, resume the session that launched you"
RESUME_ME = """

---

""" + RESUME_ME_HEADING + """

The session that launched you closed paused; its own next step waits on this work.
This work is genuinely done once Russell has submitted, merged, or confirmed whatever "done" means here, along with every step only he can take (print, sign, mail, send) other than those you hand back.
So after he approves a deliverable, present each such step and stay open for it.
Hand back a step that waits on the launcher's own work, or that he puts off to later: it gets its own report line starting `Russell still to do:`, so the launcher holds it open.
Once the work is done, first write a report to `{report}` in your own working directory (your worktree, when you entered one): a line or two on what is different in the world because you ran, with where to find it (path, link, card) and anything that differs from what the brief asked.
Leave out the steps you took and your internal details.
The command adds that report to the launcher's wake note, which the launcher reads when it wakes, with its own history but not yours, so the report is how it learns what happened.
Then run this via the Bash tool without waiting to be asked, and tell Russell in one line which session you resumed:

    {command}
"""


def _schedule_resume():
    spec = importlib.util.spec_from_file_location("schedule_resume", os.path.join(SCRIPTS, "schedule-resume.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _append_resume_me(brief, session_id, cwd, done_title):
    """Write the wake note beside the brief and append the resume-the-launcher instruction to the
    brief, once. The resume command passes the note as the launcher's follow-up prompt, so the
    launcher wakes knowing its wait on done_title is over. The launched session writes its
    report in its own working directory, since its worktree guard refuses edits in the launcher's
    checkout, and the command's --report-file adds it to the note. Returns the command."""
    schedule_resume = _schedule_resume()
    note = brief + ".resume-note.md"
    command = schedule_resume.resume_command(session_id, cwd, note_file=note)
    report = ".tmp/" + os.path.basename(brief) + ".report.md"
    command += f' --report-file "{report}"'
    schedule_resume.write_wake_note(note, done_title)
    with open(brief, encoding="utf-8") as f:
        body = f.read()
    if RESUME_ME_HEADING not in body:
        with open(brief, "w", encoding="utf-8") as f:
            f.write(body.rstrip() + "\n" + RESUME_ME.format(command=command, report=report))
    return command

WORKER_CONTRACT = """

---

## Worker contract

You are a worker for the coordinator of job `{job}`; you report to it, not to Russell.
Ask Russell only for what only he can give; anything else goes in your result file.
While a mode is on, take a step that /session-mgr:modes parks through that skill's park steps.
When they close the session, finish by writing your result as failed, with the card link under Open items.
At any other browser gate only Russell can clear, leave the tab open on it, ask Russell to clear it, and once he has, re-read the page before carrying on.
Stage nothing that reaches another person - write drafts as files and list them under Artifacts.

Write your result to `{result}`, in this shape:

```markdown
---
status: done | failed
worker: <your session short id>
finished: <date and time, Central>
---
## Summary
Three to five lines (never over ~15): what was done, what is staged, what Russell still has to do.

## Artifacts
- PR: <url>
- Draft bodies: <path>
- Data: <path to anything large>

## Open items
- Anything the coordinator must decide or pass to Russell.
```

Put anything large in its own file beside the result and list it under Artifacts.
When the result file is written, run this without waiting for anyone:

    python "{worker_done}" --job "{folder}" --slug {slug}
"""


def _in_plugin_checkout(cwd):
    """Whether `cwd` is in a checkout of the repo this plugin ships from: a folder above it holds the plugin's source."""
    path = pathlib.Path(os.path.abspath(cwd))
    return any((p / "plugins/session-mgr/.claude-plugin/plugin.json").is_file() for p in (path, *path.parents))


def _launch_account(asked, cwd):
    """The account name a fresh launch runs under: the one `asked` for, else the launching session's own
    (the docstring's --account has the rule)."""
    if asked or not os.environ.get("CLAUDE_CODE_SESSION_ID") or _in_plugin_checkout(cwd):
        return asked or bg_session.GENERAL
    return bg_session.account_name(os.environ.get("CLAUDE_CONFIG_DIR"))


def _worker_seed_file(folder, slug, anchor, job, account):
    """A copy of the brief or prompt file with the before-you-start section and the worker contract
    appended, written into the job folder beside the worker's result so the original stays untouched
    for the coordinator's next worker. Returns the copy's path."""
    with open(anchor, encoding="utf-8") as f:
        body = f.read()
    contract = WORKER_CONTRACT.format(job=job.get("job", os.path.basename(folder)),
                                      result=worker_job.result_path(folder, slug),
                                      worker_done=WORKER_DONE, folder=folder, slug=slug)
    path = os.path.join(folder, f"{slug}.brief.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write(body)
    add_duplicate_check(path, parent_id=os.environ.get("CLAUDE_CODE_SESSION_ID"), account=account)
    with open(path, "a", encoding="utf-8") as f:
        f.write(contract)
    return path


def _read_report(report_file):
    """The launched session's report. A missing one still lets the resume run, on a note that says the wait is over."""
    try:
        with open(report_file, encoding="utf-8") as f:
            return f.read()
    except OSError:
        print(f"ensure-session: no report at {os.path.abspath(report_file)}; resuming without one.")
        return None


def _add_report(prompt_file, report_file):
    """End the wake note with the launched session's report under a `## Report` heading, replacing
    the one a failed earlier attempt added, so a retried resume carries the latest report once."""
    report = _read_report(report_file)
    if report is None:
        return
    with open(prompt_file, encoding="utf-8") as f:
        note = f.read().split("\n## Report\n", 1)[0]
    with open(prompt_file, "w", encoding="utf-8") as f:
        f.write(note + "\n## Report\n\n" + report.strip() + "\n")


def _read_summary(path):
    """The one-line lead from --summary-file, or "" when there is none. A missing or unreadable file
    only costs the descriptive lead, never the launch."""
    if not path:
        return ""
    try:
        with open(path, encoding="utf-8") as f:
            return " ".join(f.read().split())
    except OSError:
        return ""


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--title", help="session name, shown in `claude agents` and the Claude app's session list")
    ap.add_argument("--cwd", "--repo", dest="cwd",
                    help="working directory for the session (a resume's own original cwd; a paused "
                         "session's recorded cwd when omitted, else the current directory)")
    seed = ap.add_mutually_exclusive_group()
    seed.add_argument("--brief", help="handoff doc (.tmp/handoff-<slug>.md) holding the full brief")
    seed.add_argument("--prompt-file", help="instructions file the session opens and follows")
    ap.add_argument("--summary-file", help="one-line summary that leads a --prompt-file seed and names the session")
    ap.add_argument("--resume", help="full guid of an existing session to continue in the background")
    ap.add_argument("--report-file", help="with --resume and --prompt-file: a report to append to the "
                    "prompt file first, deleted once the launch succeeds (the command --resume-me builds names it)")
    ap.add_argument("--home", metavar="COMPUTER", help="with --resume and --home-python: the computer the session is "
                    "on, which runs the resume when this is another one")
    ap.add_argument("--home-python", metavar="PATH", help="with --home: the Python on that computer")
    ap.add_argument("--answers", metavar="ID", help="with --resume: the recorded wait this resume ends")
    ap.add_argument("--model", help="model alias (opus/sonnet), per the handoffs skill's model-choice rule")
    ap.add_argument("--account", metavar="NAME",
                    help="run a fresh launch on the Claude account registered under NAME, or on the `general` one "
                         "(default: the launching session's, as the docstring says)")
    ap.add_argument("--worker-of", metavar="JOB_FOLDER",
                    help="launch this session as a worker of the coordinator whose job folder "
                         "(holding job.json) this is: appends the worker contract to the seed file "
                         "and registers the worker in job.json")
    ap.add_argument("--resume-me", action="store_true",
                    help="this (launching) session's next step waits on the new session's work: append "
                         "the command that resumes this session (with a wake note as its prompt) to "
                         "the brief, then close this one paused")
    ap.add_argument("--keep-open", action="store_true",
                    help="a side quest: this (launching) session carries on with its own work after "
                         "the launch, so it stays open")
    ap.add_argument("--work", metavar="KEY",
                    help="the work this session is for: recorded on the key, so a later launch on the "
                         "same key finds it (with --note, a running holder gets the note instead, exit 3)")
    ap.add_argument("--note", help="with --work: file holding the note a running holder of the work gets")
    a = ap.parse_args(argv)
    if a.home and not (a.resume and a.home_python):
        print("ensure-session: --home needs --resume and --home-python. Run the whole command you were given.")
        return 1
    if a.home and not bg_session.transcript_file(a.resume):
        return _leave_for(a)
    a.cwd = a.cwd or (a.resume and (paused_record(a.resume) or {}).get("cwd")) or os.getcwd()
    if a.keep_open and a.resume_me:
        print("ensure-session: --keep-open and --resume-me contradict each other: one stays open, "
              "the other closes paused.")
        return 1
    if a.work and a.resume:
        print("ensure-session: --work names a fresh launch's work; a resume carries on its own.")
        return 1
    if a.account and a.resume:
        print("ensure-session: --account picks a fresh launch's account; a resume picks its own.")
        return 1
    note = None
    if a.note:
        if not a.work or a.resume_me or a.worker_of:
            print("ensure-session: --note needs --work, without --resume-me or --worker-of (a hand-over "
                  "starts no session to resume this one or report to a coordinator).")
            return 1
        try:
            with open(a.note, encoding="utf-8") as f:
                note = f.read().strip()
        except OSError as e:
            print(f"ensure-session: could not read --note ({e}).")
            return 1

    brief = os.path.abspath(a.brief) if a.brief else None
    prompt_file = os.path.abspath(a.prompt_file) if a.prompt_file else None
    anchor = brief or prompt_file
    if anchor and not os.path.isfile(anchor):
        print(f"ensure-session: file not found: {anchor}")
        return 1
    if not anchor and not a.resume:
        print("ensure-session: give --brief, --prompt-file, or --resume <session guid>.")
        return 1
    if not os.path.isdir(a.cwd):
        print(f"ensure-session: working directory not found: {a.cwd}")
        return 1
    account = bg_session.GENERAL if a.resume else _launch_account(a.account, a.cwd)

    summary = _read_summary(a.summary_file)
    name = session_name(a.title or summary, "") or None
    if not a.resume and not (a.model and name):
        print("ensure-session: a fresh launch needs --model and a name (--title or --summary-file).")
        return 1

    if brief:
        brief = anchor = outside_worktree(brief)
    elif prompt_file:
        prompt_file = anchor = outside_worktree(prompt_file)

    resume_me = None
    launcher_id = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if a.resume_me:
        if a.resume or not brief or a.worker_of:
            print("ensure-session: --resume-me needs a fresh launch with --brief (a coordinator's "
                  "workers resume it through --worker-of instead).")
            return 1
        if not launcher_id:
            print("ensure-session: --resume-me runs from inside the launching session via the Bash tool, "
                  "so $CLAUDE_CODE_SESSION_ID names the session to resume; it is not set here.")
            return 1
        add_duplicate_check(brief, parent_id=launcher_id, account=account)
        resume_me = _append_resume_me(brief, launcher_id, os.getcwd(), name)

    slug = folder = None
    if a.worker_of:
        folder = os.path.abspath(a.worker_of)
        if a.resume or not anchor:
            print("ensure-session: --worker-of needs a fresh launch with --brief or --prompt-file.")
            return 1
        try:
            job = worker_job.read_job(folder)
        except (OSError, ValueError) as e:
            print(f"ensure-session: no readable job.json in {folder} ({e}).")
            return 1
        slug = worker_job.unique_slug(job, a.title or summary)
        seed_file = _worker_seed_file(folder, slug, anchor, job, account)
        if brief:
            brief = seed_file
        else:
            prompt_file = seed_file

    if a.report_file and a.resume and prompt_file:
        _add_report(prompt_file, a.report_file)
    short_id, receipt = ensure_session(cwd=a.cwd, model=a.model, name=name, brief=brief,
                               prompt_file=prompt_file, lead=summary, resume=a.resume,
                               work=a.work, note=note, account=account)
    if short_id and a.report_file and a.resume and prompt_file and os.path.isfile(a.report_file):
        os.remove(a.report_file)  # consumed, so a later run of a brief with the same name never picks it up
    if short_id and a.resume and a.answers:
        bg_session.end_waits_on(a.resume, {a.answers})
    if short_id == bg_session.HANDED:
        if a.resume:
            print(f"That session is already running again as {receipt}, so it was handed the follow-up; "
                  "nothing was launched.")
            return 0
        print(f"Handed to the running session {receipt}, which already holds this work; nothing was launched.")
        return 3
    if not short_id:
        print("ensure-session: `claude --bg` launch failed or returned no session id; nothing was launched.")
        return 1
    if slug:
        worker_job.register_worker(folder, slug, short_id)
        print(f"Registered worker {slug} ({short_id}); its result goes to {worker_job.result_path(folder, slug)}.")
    print(f"Launched in the background: the '{name or 'resumed session'}' session. "
          f"Reach it from the Claude app or claude.ai/code, or `claude attach {short_id}` / `claude logs {short_id}` here "
          f"(id {short_id}, {receipt}; name the session to Russell by its title).")
    if resume_me:
        print("The brief now ends with the command that resumes this session when that work is done. "
              "When a Trello card tracks the work, record the pause on it per resume-on-completion.md step 3. Then close this "
              "session paused this turn: session-mgr:close with --pause (a drainer worker: close-session.py --pause).")
    _record_launch(a, short_id, receipt, name or summary, bool(resume_me), bool(slug))
    return 0


def _leave_for(a):
    """Send this resume to the computer the session is on."""
    args = [part for flag, value in vars(a).items() if value and flag not in ("home", "home_python", "report_file")
            for part in ["--" + flag.replace("_", "-"), value][:1 if value is True else 2]]
    try:
        resume_requests.leave(a.home, a.home_python, a.resume, args, a.report_file and _read_report(a.report_file))
    except OSError as e:
        print(f"ensure-session: that session is on {a.home}, and the request to resume it there could not be saved ({e}). "
              "Tell Russell, with your report, since no message reaches a paused session.")
        return 1
    if a.report_file:
        with contextlib.suppress(OSError):
            os.remove(a.report_file)
    print(f"That session is on {a.home}. The resume is saved here and on its way there, tried again every few minutes "
          "while that computer can't be reached. Nothing more to do here.")
    return 0


def _record_launch(a, short_id, receipt, title, resume_me, is_worker):
    """Record the launch for the Stop hook and print what this session does next. A resume of an
    existing session, a coordinator's worker, and a launch from outside any session are not a handoff
    from a session that then has to decide, so they record nothing for the Stop hook.

    A fresh launch that carries this session's work (any but a keep-open side quest, a coordinator's
    worker included) is also recorded as a handoff link, so the drainer reads the new session as
    holding this session's item while it runs. One this session waits on is recorded as a wait too."""
    session_id = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if a.resume or not session_id:
        return
    if not a.keep_open:
        try:
            record_handoff(session_id, receipt)
            if resume_me or is_worker:
                record_wait(session_id, receipt, title)
            else:
                drop_waits(session_id)  # the new session holds the work now, an earlier wait included
        except Exception:  # best-effort, like the duplicate check: a bad record never fails a done launch
            pass
    if is_worker:
        return
    mode = "resume" if resume_me else "keep-open" if a.keep_open else "handoff"
    if not launch_marker.write(session_id, mode, title or "", short_id):
        print(f"WARNING: session {session_id} has no entry in the live-session registry "
              f"({launch_marker.session_registry.REGISTRY_PATH}), so the Stop hook cannot hold it to this launch. "
              "A session always registers at start, so this is a bug: the SessionStart hook did not run for "
              "this session, or another session's registry write overwrote its entry. Tell Russell, then "
              "follow the close-or-keep-open instruction below by hand.")
    if mode == "handoff":
        print("Next for this session: the new session now holds the work, so close this one in this same "
              "turn with session-mgr:close (a drainer worker: close-session.py). If Russell asked you to "
              "carry on with your own work after this launch, run `python \""
              + os.path.join(SCRIPTS, "launch_marker.py") + "\" keep-open` instead. If your own next "
              "step waits on the launched work, you needed --resume-me.")


if __name__ == "__main__":
    if sys.stdout:  # None under pythonw with no redirected handles
        sys.stdout.reconfigure(errors="replace")  # a session title can hold characters the console can't encode
    sys.exit(main())
