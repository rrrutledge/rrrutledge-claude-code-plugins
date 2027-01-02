#!/usr/bin/env python
"""PreToolUse hook entrypoint: orchestrates enforcement + approval.

Decision order (preserved from the original single-file hook):
  PowerShell tool  -> deny (use the Bash tool)
  Write / Edit     -> writes.decide_write_edit
  mcp__*           -> mcp.classify_mcp_tool
  Workflow         -> workflow.classify_workflow_tool (blanket-approved saved names,
                       or an AI safety verdict on an inline script's agent() prompts;
                       an unsafe verdict prompts)
  EnterWorktree    -> worktree_tool.classify_enter_worktree (approved only when creating
                       fresh with no path; any explicit path is denied with a redirect to
                       work the worktree directly instead, since Claude Code's own
                       permission-root confirmation for any relocation can't be suppressed
                       by any hook)
  ExitWorktree     -> worktree_tool.classify_exit_worktree (keep, or a remove the
                       tool itself won't force past unsaved work; a forced
                       discard is denied with a redirect to git worktree remove)
  TaskStop         -> approved when its only input is a task_id: task ids are scoped to
                       this session, so the call stops only a background task the session
                       started, the same own-descendant standard the kill rule applies
  Bash             -> shell.rewrite_for_judging, then enforce.enforce_bash (deny),
                       then a defer if the rewrite is unsure, then per-segment
                       trust (allow), except that a trusted command that
                       starts jobs with `&` and then `wait`s is denied,
                       inside a subshell group too
                       (BACKGROUND_JOB_REASON gives the reason). A call headed
                       for a defer is denied when it passes a flag its program
                       doesn't have (unknown_flags.py), bash can't parse it
                       (enforce.detect_syntax_error), or it would pass as two
                       calls (find_split_block)
  anything else    -> defer (no output)

A Bash or MCP call headed for a defer is first offered to
transcript_approval.approves, which allows it when it is an eligible shape and
Russell's own words in the current turn asked for it.

Output uses the current hook schema: an allow, deny, or ask permissionDecision,
or no decision at all to defer to the normal permission flow (a manual prompt).
The README's "Three decisions" says which calls deny, ask, and defer. A defer
that carries a reason for Claude puts it in additionalContext, which adds no
decision.

After deciding, a run in which the AI judged a command SAFE starts the rule
proposer in the background (journal.start_proposer).

The same entrypoint also takes the PermissionRequest event, which Claude Code
sends only when it is about to show a prompt. For that event the hook first
offers the call to transcript_approval.approves_general, the general path for
a call no entry covers, and allows it when that approves. A Bash call that runs
a script it just copied to another computer is then denied
(ssh_hosts.find_copied_run_block); this block waits for this event, so it never
overrides an allow rule. Otherwise the hook starts the call's investigation
(prompts.on_prompt) and decides nothing.

Library modules live in safe_compounds/. Set SAFE_COMPOUNDS_DISABLE_AI=1 to
disable Haiku fallbacks; SAFE_COMPOUNDS_TRUSTED_JSON to pin the trusted set.
"""
import functools
import json
import os
import re
import sys
import tempfile
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from safe_compounds import ai, checks, config, curl_judge, journal, paths, prompts, scripts, ssh_hosts, tasks, transcript_approval  # noqa: E402
from safe_compounds.approve import (  # noqa: E402
    after_first_writer, files_written_by, find_job_spec_block, find_test_beside_change_block, find_unquoted_url_block,
    is_segment_trusted, leaves_test_files_alone, only_harmless_exports,
)
from safe_compounds.commands import describe_taskkill, set_written_beside  # noqa: E402
from safe_compounds.enforce import detect_syntax_error, enforce_bash  # noqa: E402
from safe_compounds.log import log_debug  # noqa: E402
from safe_compounds.mcp import classify_mcp_tool  # noqa: E402
from safe_compounds.program_forms import note_lead_segment  # noqa: E402
from safe_compounds.shell import (  # noqa: E402
    SHELL_RESERVED_WORDS, first_word, rewrite_for_judging, set_exports_are_harmless, set_variables_may_change,
    sets_variables, split_segments, strip_command_prefixes,
)
from safe_compounds.tofu_tests import set_test_files_may_change  # noqa: E402
from safe_compounds.trust import get_trusted  # noqa: E402
from safe_compounds.unknown_flags import find_unknown_flag_block  # noqa: E402
from safe_compounds import workflow  # noqa: E402
from safe_compounds.workflow import classify_workflow_tool  # noqa: E402
from safe_compounds.worktree_tool import classify_enter_worktree, classify_exit_worktree  # noqa: E402
from safe_compounds.writes import decide_write_edit  # noqa: E402

POWERSHELL_TOOL_REASON = (
    'BLOCKED: PowerShell tool is disabled per global CLAUDE.md rule '
    '("Always use Bash tool, never PowerShell tool"). Re-issue this command using the Bash tool. '
    'For Windows-specific operations, use bash equivalents or a Python script in .tmp/. '
    'Running pwsh or powershell from Bash is blocked too.'
)

# A command this hook would otherwise approve can still prompt when it starts
# jobs with `&` and then `wait`s for them: Claude Code runs its own
# background-operator safety check after the hook and can ask for approval on
# such a fan-out whatever the hook decided (the transcript records reasonCode
# "safetyCheck", circuitBreaker "backgroundOperator"). That prompt stalls a
# background session until someone answers it, and no `tools/explain.py`
# investigation would start, because an approved call is never deferred
# (prompts.py). The Bash tool's own
# run_in_background runs each job without the operator, so such a call is
# blocked with a redirect to it. A lone `&` with no `wait` detaches a process to
# outlive the call, which run_in_background can't replace, so it stays approved.
BACKGROUND_JOB_REASON = (
    'BLOCKED: this command starts jobs with `&` and then `wait`s for them, and Claude Code\'s '
    'own background-operator safety check can ask the user to approve it even when this hook '
    'approves it, which stalls the session until someone answers. Run each job as its own Bash '
    'call with `run_in_background: true` (you are notified as each one finishes), or run the '
    'jobs one after another in a single call.'
)


def allow():
    print(json.dumps({'hookSpecificOutput': {
        'hookEventName': 'PreToolUse', 'permissionDecision': 'allow'}}))
    sys.exit(0)


def deny(reason):
    # Claude Code itself can refuse a write to .tmp/, so each message that sends work there also names a
    # place outside the checkout.
    # The subprocess block judges only scripts in `.tmp/`, so naming another folder there would route around it.
    if '.tmp/' in reason and 'scratchpad' not in reason and 'subprocess' not in reason:
        temp = tempfile.gettempdir().replace('\\', '/')
        reason += (
            ' If Claude Code refuses a write to .tmp/ because a background job has no worktree yet, use the '
            f'session scratchpad or a folder under {temp}/, and write its path out in full.'
        )
    print(json.dumps({'hookSpecificOutput': {
        'hookEventName': 'PreToolUse', 'permissionDecision': 'deny',
        'permissionDecisionReason': reason}}))
    sys.exit(0)


def defer(reason='', segment=None, context=None, ask=None, refused=None):
    """Leave the call to a prompt: no decision, or an `ask` decision when `ask`
    holds text to show the user, which only an `ask` can put in the prompt. With auto_explain_repo set, the call is
    recorded for an investigation first (prompts.py). `context` is told to Claude.

    First, a call Russell's own words in the current turn asked for is approved
    instead (transcript_approval.py); `refused` lists a Bash command's refused
    segments for that check, and an MCP call needs none."""
    call = prompts.current_call()
    if (refused or (call.get('tool_name') or '').startswith('mcp__')) and transcript_approval.approves(call, refused):
        log_debug("DECISION: Allow (Russell asked for this call in the current turn)")
        allow()
    if reason:
        prompts.record_defer(reason, segment)
    output = {}
    if context:
        output['additionalContext'] = context
    if ask:
        output.update(permissionDecision='ask', permissionDecisionReason=ask)
    if output:
        print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse', **output}}))
    sys.exit(0)


def refused_segments(segments, untrusted, trusted):
    """Every refused segment, when the first one, `untrusted`, is a shape
    transcript_approval.py may approve; else None. The segments after it are
    judged only then, so a command headed for a plain prompt has only its
    first refused segment judged, and one whose later segment sets a block
    reason is left to prompt."""
    if not transcript_approval.matches_segment(untrusted):
        return None
    rest = untrusted_unless_blocked(segments[segments.index(untrusted) + 1:], trusted)
    return None if rest is None else [untrusted] + rest


def untrusted_unless_blocked(segments, trusted):
    """The segments the hook refuses, or None when a script check set a block reason."""
    refused = [seg for seg in segments if not is_segment_trusted(seg, trusted)]
    return None if scripts.get_block_reason() else refused


# Commands whose effect on the shell a second call wouldn't have, beyond the
# ones shell.sets_variables knows. `export` is listed because sets_variables
# passes a checked export (shell.is_checked_export), which a second call would
# still lose.
_SHELL_STATE_WORDS = frozenset(
    {'exec', 'export', 'set', 'shopt', 'trap', 'umask', 'ulimit', 'alias', 'exit', 'return'})
# A command with more boundaries than this prompts, since each one is tried.
_MOST_BOUNDARIES = 8


def split_call(command):
    """`(operator, first, second)` for a `&&`, `;` or newline where `command`
    splits into two calls that would each be approved, else None. None too when
    two calls wouldn't do what one does: it holds `||` or a compound construct,
    the first call would change the shell the second runs in, or the second
    reads `$?`, `$!`, `$_` or `PIPESTATUS`."""
    found = []
    stripped = [s.strip() for s in split_segments(command, boundaries=found) if s.strip()]
    # A boundary with nothing since the one before it, nothing after it, or a
    # pipe still open before it doesn't end one command and start another.
    ends = [0] + [end for _, end, _ in found]
    boundaries = [(start, end, operator) for since, (start, end, operator) in zip(ends, found)
                  if command[since:start].strip() and command[end:].strip()
                  and not command[:start].rstrip().endswith(('|', '|&'))]
    if (len(boundaries) > _MOST_BOUNDARIES
            or any(operator == '||' for _, _, operator in boundaries)
            or any(s.lstrip('! ').startswith(('(', '{', '[[')) or s.endswith('{') or s.split()[0] in SHELL_RESERVED_WORDS
                   for s in stripped)):
        return None
    for start, end, operator in reversed(boundaries):
        first, second = command[:start].strip(), command[end:].strip()
        if re.search(r'\$\{?[?!_]|PIPESTATUS', second):
            continue
        # In `a && b; c`, c runs whatever a does, which "b; c only if a
        # succeeded" would lose.
        if operator == '&&' and any(later != '&&' for at, _, later in boundaries if at > start):
            continue
        if any(sets_variables(s) or _SHELL_STATE_WORDS.intersection(strip_command_prefixes(s.split())[:1])
               for s in split_segments(first, process_substitution=True)):
            continue
        if passes_in_calls(first) and passes_in_calls(second):
            return operator, first, second
    return None


@functools.cache
def passes_in_calls(command):
    """True when `command`, run as its own call, would be approved, or would be
    once split again. Cached, since the halves repeat and the hook runs one
    process per call."""
    paths.reset_pending_worktree_paths()
    if enforce_bash(command, written=command):
        return False
    passed = untrusted_unless_blocked(*prepare_segments(command)) == []
    scripts.reset_block_reason()
    return passed or split_call(command) is not None


def find_split_block(command):
    """A message asking for two calls when `command` is headed for a prompt and
    two calls would each be approved on the files as they are now, else None.
    The hook reads files and folders before the first command runs, so it can't
    approve a later command on a file or folder an earlier one may change; in
    its own call that later command is judged on what is there. The trial makes
    no AI call, so a half that needs the AI's verdict counts as refused."""
    try:
        with ai.no_calls(), paths.trial():
            split = split_call(command)
    finally:
        prepare_segments(command)  # the trial replaced this command's state
        scripts.reset_block_reason()
    if not split:
        return None
    operator, first, second = split
    condition = ' Run the second only if the first succeeds.' if operator == '&&' else ''
    return (
        'BLOCKED: this call is headed for a prompt, and the hook would approve it as two calls: the hook checks '
        'every command before the first one runs. Run it as two calls, split between '
        f'`{first.splitlines()[-1][-60:]}` and `{second.splitlines()[0][:60]}`.{condition}'
    )


def deny_if_unparseable(command):
    """Deny a command headed for a prompt that bash can't parse."""
    reason = detect_syntax_error(command)
    if reason:
        log_debug(f"DECISION: Deny (syntax error): {reason[:120]}")
        deny(reason)


def prepare_segments(judged, written=None):
    """The non-empty segments of a rewritten command and the trusted set, with
    the per-command state the segment checks read set from them. `written` is
    the command before the rewrite, when that differs."""
    non_empty = [s for s in split_segments(judged, process_substitution=True) if s.strip()]
    set_variables_may_change(len(non_empty) > 1 and any(sets_variables(s) for s in non_empty))
    set_exports_are_harmless(only_harmless_exports(non_empty))
    set_written_beside(files_written_by(after_first_writer(non_empty)))
    note_lead_segment(non_empty)
    ssh_hosts.note_feeds(written or judged)
    tasks.note_registrations(written or judged)
    set_test_files_may_change(not all(map(leaves_test_files_alone, non_empty)))
    paths.record_assigned_vars(non_empty)
    return non_empty, get_trusted()


def bash_refused(command):
    """Every segment of `command` the hook refuses, or None when it is unsure
    how bash reads the command or a script check set a block reason. No
    segment gets a second AI verdict: PreToolUse already asked for one."""
    judged, unsure, _ = rewrite_for_judging(command)
    if unsure:
        return None
    with ai.no_calls():
        return untrusted_unless_blocked(*prepare_segments(judged, command))


def on_permission_request(data):
    """Claude Code is about to prompt for the call in `data`: allow it when the
    general transcript path approves it, deny it when it runs a script it just
    copied to another computer, else start its investigation. Only a
    call that would really prompt pays for the general path's AI call, and an
    error in that path counts as no approval."""
    reset_state(data)
    try:
        if data.get('tool_name') == 'Bash' and transcript_approval.general_wanted(data):
            refused = bash_refused((data.get('tool_input') or {}).get('command', ''))
            if transcript_approval.approves_general(data, refused):
                log_debug("DECISION: Allow at PermissionRequest (Russell asked for this call in the current turn)")
                print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PermissionRequest',
                                                         'decision': {'behavior': 'allow'}}}))
                return
    except Exception:
        log_debug(f"transcript approval: general: failed, prompting:\n{traceback.format_exc()}")
    if data.get('tool_name') == 'Bash':
        command = (data.get('tool_input') or {}).get('command', '')
        block = ssh_hosts.find_copied_run_block(command, lambda: bash_refused(command))
        if block:
            log_debug(f"DECISION: Deny at PermissionRequest (copy then run): {block[:80]}")
            print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PermissionRequest',
                                                     'decision': {'behavior': 'deny', 'message': block}}}))
            return
    prompts.on_prompt(data)


def waits(segments):
    return any(first_word(s) == 'wait' for s in segments)


def handle_bash(command):
    if not command:
        defer('empty Bash command')

    log_debug(f"=== Hook evaluating command: {command[:200]}")

    judged, unsure, backgrounded = rewrite_for_judging(command)
    if unsure:
        # `(a & b & wait)` is judged as `a & b & wait`, so it gets the same
        # decision as those jobs without the parentheses. A trusted one is then
        # denied (BACKGROUND_JOB_REASON).
        text, in_doubt, _ = rewrite_for_judging(command, group_jobs=True)
        if not in_doubt and waits(split_segments(text)):
            judged, unsure, backgrounded = text, False, True
    reason = enforce_bash(judged, written=command)
    if reason:
        log_debug(f"DECISION: Deny (enforce): {reason[:80]}")
        deny(reason)
    if unsure:
        deny_if_unparseable(command)
        log_debug("DECISION: Defer (unsure how bash reads a quote, `#`, or `&`)")
        defer('unsure how bash reads a quote, `#`, or `&` in this command')

    non_empty, trusted = prepare_segments(judged, command)
    if not non_empty:
        allow()  # only comments and separators: nothing runs

    untrusted = next((seg for seg in non_empty if not is_segment_trusted(seg, trusted)), None)
    if untrusted is not None:
        # With `||`, a call that fails on its flag can be the intended path to
        # the fallback.
        block = (scripts.get_block_reason() or find_unquoted_url_block(non_empty)
                 or find_job_spec_block(non_empty)
                 or find_test_beside_change_block(non_empty, trusted)
                 or ('||' not in judged and find_unknown_flag_block(non_empty)))
        if block:
            log_debug(f"DECISION: Deny (script, URL, job spec or flag check): {block[:80]}")
            deny(block)
        deny_if_unparseable(command)
        unsafe = scripts.get_unsafe_reason()
        # A split inside a group could move output out of the group's pipe.
        grouped = judged != rewrite_for_judging(command, keep_groups=True)[0]
        block = not backgrounded and not grouped and find_split_block(judged)
        if block:
            log_debug(f"DECISION: Deny (split into two calls): {block[:80]}")
            deny(block)
        log_debug(f"DECISION: Defer (not all segments trusted){' - script judged unsafe' if unsafe else ''}")
        # ssh_hosts._read_decision looks for any unsafe verdict, a script's or not.
        context = unsafe or ('judged unsafe' if paths.on_another_computer() and ai.judged_unsafe() else None)
        defer(f"{'script judged unsafe' if unsafe else 'segment not trusted'}: {untrusted[:300]}",
              untrusted, context=context, ask=describe_taskkill(non_empty),
              refused=refused_segments(non_empty, untrusted, trusted))

    # No $()-substitution re-check is needed here: enforce_bash() blocks any
    # command containing a $() / backtick substitution before this point, so by
    # the time a command reaches approval it provably has none. (The original
    # single-file hook carried a substitution-trust loop here that was therefore
    # unreachable; extract_substitutions remains in shell.py as a tested helper.)

    if backgrounded and waits(non_empty):
        log_debug("DECISION: Deny (background jobs then wait): Claude Code's own check can prompt anyway")
        deny(BACKGROUND_JOB_REASON)

    log_debug("DECISION: Allow")
    allow()


def main():
    try:
        data = json.load(sys.stdin)
    except Exception:
        defer()
    decide(data)


def decide(data):
    """Print the decision on one hook input, and exit."""
    if isinstance(data, dict) and data.get('hook_event_name') == 'PermissionRequest':
        try:
            on_permission_request(data)
        except Exception:
            log_debug(f"PermissionRequest failed, leaving the prompt:\n{traceback.format_exc()}")
        sys.exit(0)

    try:
        dispatch(data)
    except Exception:
        log_debug(f"HOOK CRASHED, deferring to normal permission flow:\n{traceback.format_exc()}")
        defer(f'the hook crashed: {traceback.format_exc(limit=1).strip()[-300:]}')
    finally:
        journal.start_proposer()  # every decision leaves by sys.exit, so this runs after it


def note_entered_worktree(tool_input):
    """Record the worktree an EnterWorktree call with a plain `name` makes."""
    name = tool_input.get('name') or ''
    top = paths.git_work_tree_top(os.environ.get('CLAUDE_CWD', os.getcwd()))
    if top and name and '/' not in name:
        paths.note_new_worktree(os.path.join(top, '.claude', 'worktrees', name))


def reset_state(data):
    config.reset()
    prompts.set_call(data)
    paths.reset_pending_worktree_paths()
    paths.reset_allowed_edit_rules()
    scripts.reset_block_reason()
    workflow.reset_unsafe_reason()
    checks._remote_refs.cache_clear()
    ai.forget_verdicts()
    curl_judge.forget_probes()


def dispatch(data):
    reset_state(data)

    tool = data.get('tool_name')
    tool_input = data.get('tool_input', {})

    if tool == 'PowerShell':
        log_debug("DECISION: Deny (PowerShell tool)")
        deny(POWERSHELL_TOOL_REASON)

    if tool == 'Read':
        file_path = tool_input.get('file_path', '').replace('\\', '/')
        import re
        m = re.search(r'(^|/)\.claude/([^/]+)/', file_path)
        if m and m.group(2) in {
            'agents', 'commands', 'navigation', 'rules', 'screenshots',
            'skills', 'teams', 'templates', 'test-plans', 'worktrees',
        }:
            log_debug(f"DECISION: Allow Read from .claude/{m.group(2)}/: {file_path[:100]}")
            allow()
        defer('Read outside the .claude folders the hook approves')

    if tool in ('Write', 'Edit'):
        file_path = tool_input.get('file_path', '')
        decision, reason = decide_write_edit(file_path)
        log_debug(f"DECISION: {decision} Write/Edit: {file_path[:100]}")
        if decision == 'allow':
            allow()
        if decision == 'block':
            deny(reason)
        defer('Write/Edit outside the folders the hook approves')

    if tool and tool.startswith('mcp__'):
        if classify_mcp_tool(tool, tool_input):
            log_debug(f"DECISION: Allow MCP tool {tool}")
            allow()
        defer('MCP tool not approved by verb or config')

    if tool == 'Workflow':
        if classify_workflow_tool(tool_input):
            log_debug(f"DECISION: Allow Workflow {tool_input.get('name')}")
            allow()
        unsafe = workflow.get_unsafe_reason()
        verdict = 'judged unsafe' if unsafe else 'could not decide on'
        log_debug(f"DECISION: Defer (Workflow script the AI {verdict})")
        defer(f"Workflow script the AI {verdict}", context=unsafe)

    if tool == 'EnterWorktree':
        approved, reason = classify_enter_worktree(tool_input)
        if approved:
            note_entered_worktree(tool_input)
            log_debug(f"DECISION: Allow EnterWorktree {tool_input.get('path') or tool_input.get('name')}")
            allow()
        log_debug(f"DECISION: Deny EnterWorktree (path given, redirecting to direct access): {tool_input.get('path')}")
        deny(reason)

    if tool == 'ExitWorktree':
        decision, reason = classify_exit_worktree(tool_input)
        if decision == 'allow':
            log_debug(f"DECISION: Allow ExitWorktree action={tool_input.get('action')}")
            allow()
        if decision == 'block':
            log_debug("DECISION: Deny ExitWorktree discard_changes, redirecting to git worktree remove")
            deny(reason)
        defer('ExitWorktree form the hook does not approve')

    if tool == 'TaskStop':
        task_id = tool_input.get('task_id')
        if isinstance(task_id, str) and task_id and set(tool_input) == {'task_id'}:
            log_debug(f"DECISION: Allow TaskStop {task_id}")
            allow()
        defer('TaskStop form the hook does not approve')

    if tool != 'Bash':
        defer(f'{tool} is a tool the hook does not judge')

    handle_bash(tool_input.get('command', ''))


if __name__ == '__main__':
    main()
