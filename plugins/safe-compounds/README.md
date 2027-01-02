# safe-compounds

A `PreToolUse` hook that lets long Claude Code sessions run without a stream of
permission prompts - **without** `--dangerously-skip-permissions`. It
auto-approves what it can prove is safe, and when it can't prove safety, it asks
for the command in a form it *can* check.

This plugin is the repo-managed, tested successor to a hand-maintained
single-file hook.

## Philosophy

**Allow as much as can be allowed safely; everything else falls through to a
normal prompt.** Two things are "safe":

1. **Read-only operations** - they can't change anything (`ls`, `grep`,
   `git status`, `gh pr list`, a GET request that writes no local file).
2. **Operations that are surely reversible** - the effect can be undone, so the
   worst case is cheap. Opening a PR (you can close it), making a commit (you can
   revert it), creating a branch or label (you can delete it), an MCP "create"
   (you can delete it). These get approved even though they write.

Reversibility turns on who sees the change.
A change only you see - local files, a throwaway folder, a setting on your own machine - costs little to undo.
A change others see or act on - a sent message, a published page, shared state - can't be pulled back, so it isn't surely reversible.
A small, deletable side effect others might see (an empty workspace) doesn't change a read-only call's standing, but a call whose purpose is to change what others see stays a prompt.

What is *not* safe - irreversible or unknowable - is never auto-approved by the allowlist.
It isn't forbidden; it just falls through to a manual prompt so you decide.
The hook is deliberately **deny-by-default**: it approves from an allowlist of known-safe forms rather than trying to enumerate everything dangerous.
Two exceptions approve outside the allowlist: what is yours to change because of where it sits (a [trusted location](#trusted-locations), or the database of a local project's container, per the [`containers.py` docstring](safe_compounds/containers.py)), and a call you asked for in the current turn ([Calls you ask for](#calls-you-ask-for)).

Cloud, container, infrastructure, and database CLIs reach live systems, so for them safe means looking, plus the local setup named in the [`cloud.py` docstring](safe_compounds/cloud.py).
A local project's container database is the exception named above.

When no rule covers a command or a script, the command and script judges apply this same two-part standard, written for the model once in [`standard.py`](safe_compounds/standard.py), which also says where the curl and workflow judges differ.
`tools/judge_eval.py` measures a change to that text; its docstring says when and how to run it.

## Vocabulary

- **trusted** - the allowlist *data*: names that are pre-allowed. The bare
  command set `TRUSTED_COMMANDS` (e.g. `ls`, `grep`) plus the per-tool
  `*_TRUSTED_SUBCOMMANDS` sets, `GH_AI_TRUSTED_PAIRS`, and the trusted sets in
  `cloud.py`.
  Fed by `TRUSTED_COMMANDS` + config + your settings.json.
- **rule** - an entry that approves a program in only some of its forms: data in `tool_rules.json` (`rules.py`) or code in `CHECKERS` (`program_forms.py`); [Rule or code](#rule-or-code) says which.
- **spec** - a program's file in `safe_compounds/specs/`, which the shape engine reads; see [Programs with a spec](#programs-with-a-spec).
- **safe** - a checker's *verdict* that a specific command or segment may be
  auto-allowed (the `is_*_safe` functions).
- **allow / block / prompt** - the three decisions the hook emits.

("allowed" appears only for filesystem dirs your settings.json grants Edit/Write
on - a separate idea.)

- **trusted location** - a folder approved by where it sits; see [Trusted locations](#trusted-locations).

## Trusted locations

A trusted location is a folder where a command may run, write, edit, or delete without a prompt:

- **A temp folder anywhere on disk**: a `.tmp` folder, the jobs folder of a Claude config folder, and system temp.
  What lands there is throwaway.
- **Any Git work tree**, outside its `.git` folder: whatever is worth keeping there goes into Git, so the rest of the tree is disposable.

Checks that decide by where a path sits, other than the `icacls` permission change, start from this one definition, `is_in_trusted_location` in `paths.py`, then add or remove places by their own rules.
The docstring of each check says which: `_dest_allowed` in `commands.py` for writes, `_rm_ok` in `program_forms.py` for deletes, `writes.py` for Write/Edit, and `wildcards.py` for a wildcard, which is judged by the files it matches unless its fixed start settles how the program reads it.
The `icacls` permission change is judged by the home folder alone (`_icacls_ok` in `program_forms.py`).

Downloaded or unzipped files can land in a trusted location and then run unread; that is an accepted cost of not prompting there.

## Three decisions

For each tool call the hook produces one of:

- **ALLOW** - auto-approve (read-only or surely-reversible).
- **PROMPT** - add no decision and let Claude Code's normal permission flow ask you.
  This is the default for anything not provably safe, a script or Workflow the AI judges unsafe included; Claude is told the judge's reason.
  Your allow rules in settings still apply to a call that prompts, so any allow rule matching it runs it, even a script the AI judged unsafe.
  The exception is a refused `taskkill //PID` whose targets the hook can describe: the hook returns an `ask` decision, so the prompt can name what the call would stop, even when an allow rule matches (the `describe_taskkill` docstring in `commands.py` says which calls).
  A call that would prompt can run instead when your own words in the current turn asked for it ([Calls you ask for](#calls-you-ask-for) says which calls).
- **BLOCK** - deny *with a corrective message*. A block does **not** mean
  "forbidden". It means the hook asks for a different call: an equivalent form it
  can validate when the command's safety can't be statically determined -
  e.g. move complex bash into a `.tmp/` Python script (which it can read and
  check), or use the Write tool instead of `>` redirection - or a corrected one
  when the call would fail as written (a nonexistent flag, or a command bash can't parse),
  or the same work in a place the hook approves (a new worktree under `.claude/worktrees/`, or a GitHub repo's clone at `~/Dev/<owner>/<repo>`).
  A block overrides your allow rules, so it is kept for those three cases.

## What it does

A compound command (`a && b | c & d`) is split into segments, and it is approved only if *every* segment is.
Each kind of call is judged in one place, and the docstrings, comments, and `why` texts there hold its specific rules:

| Call | What the hook decides | Where its rules live |
|------|-----------------------|----------------------|
| A program safe in every form | Approves it by name | `TRUSTED_COMMANDS` in `trust.py` |
| A program safe in some forms | Approves those forms | `tool_rules.json` or `CHECKERS` in `program_forms.py` ([Rule or code](#rule-or-code)) |
| `git` | Approves reads and what Git can undo | `specs/git.json` and `checks.py` ([Programs with a spec](#programs-with-a-spec)) |
| `gh`, `glab`, and the package managers | Approves reads and reversible writes | `commands.py` |
| `curl`, file copies and moves, and opening a file or browser | Approves by the URL or path the call names, the files a `curl` writes included | `commands.py`; `curl_files.py` for the files a `curl` writes; `archives.py` for archives; `program_forms.py` for `scp` |
| A builtin or `${...}` that reads quoted text a second time, as code (`test -v`, `printf -v`, `[[ ... -eq ... ]]`) | Approves text known to be inert | `evaluated.py` |
| A command that sets a variable which changes the code a later one loads or the server it reaches (`PATH`, `BASH_ENV`, `GH_HOST`) | Approves values known to be harmless | `sets_code_loading_variable` in `approve.py` |
| Cloud, container, infrastructure, and database CLIs | Approves looking, plus local setup | `cloud.py` |
| `docker exec` of a database client in a local project's container | Approves reads and writes of that database | `containers.py` |
| `python`, `node`, `perl`, and batch files, and `prove` | Approves a call whose code the hook has checked or whose script sits in a trusted folder | `scripts.py` |
| `go test` and `go vet` | Approves runs on a repo's own code | `go_tests.py` |
| A Windows Terminal tab (`wt`) | Approves a tab that attaches to a background session or runs a python or perl script from a trusted script folder, and BLOCKs PowerShell in a tab | `terminal_tab.py` |
| A wrapper (`env`, `timeout`, `xargs`, `find -exec`) | Judges each command it runs | `wrappers.py`, `approve.py` |
| A form the hook can't read, or one with a better equivalent | BLOCKs it, naming the form to use | `blocks.json` for a program, subcommand words, a flag or an API endpoint; `enforce.py` for the rest; `"on_use": "block"` entries in `specs/` |
| A call that passes a flag its program doesn't have | BLOCKs it, naming the flag | `unknown_flags.py` |
| A call that would prompt, though the hook would approve it as two calls | BLOCKs it, asking for two calls | `find_split_block` in `hook.py` |
| Write and Edit | Approves trusted locations, redirects stray temp files to `.tmp/`, and blocks creating a folder outside the places it names | `writes.py` |
| MCP tools | Approves read-only and reversible verbs | `mcp.py` |
| Workflow | Approves saved workflows you name, and has the AI read an inline script's prompts | `workflow.py` |
| EnterWorktree and ExitWorktree | Approves a new worktree and a leave that loses no work | `worktree_tool.py` |
| TaskStop | Approves stopping a task this session started | `hook.py` |

## Programs with a spec

A program with a file in `safe_compounds/specs/` (git) is judged by the shape engine in `engine.py`, whose docstring defines the spec format, the roles and the config rule, and gives the order of decisions under "Where a call lands".
The named checks a spec entry calls live in `checks.py`.

`tools/spec_skeleton.py` generates a new spec's skeleton from the program's help output; its docstring gives the steps.

## Configuration

The plugin ships with **no organization-specific data**. Supply your own via a
machine-local JSON file at `~/.claude/safe-compounds-config.json` (or the path in
`SAFE_COMPOUNDS_CONFIG_JSON`). All keys are optional; defaults are empty (trust
nothing extra - curl is then limited to localhost and GETs, no MCP server is
blanket-approved, etc.).

```json
{
  "trusted_commands": ["mycli"],
  "curl_domains": ["atlassian.net", "mycorp.sharepoint.com"],
  "mcp_blanket_servers": ["plugin_product-management_atlassian"],
  "mcp_blanket_tools": ["mcp__claude_ai_Gmail__apply_sensitive_message_label"],
  "trusted_script_dirs": ["~/tools"],
  "trusted_destination_dirs": ["~/OneDrive/Deliverables"],
  "recoverable_delete_dirs": ["~/OneDrive/Scratch"]
}
```

A script in a [trusted location](#trusted-locations), the Claude config folder, another account's plugin cache (`~/.claude-<name>/plugins/cache`), or a `trusted_script_dirs` folder runs without the AI check of its contents, and so do tests there, in the forms the `scripts.py` and `go_tests.py` docstrings allow.
Any other script gets the check; for one that `ssh` would run on one of your own computers, the `ssh_hosts.py` docstring says where it is judged and when it prompts.

A `trusted_script_dirs` entry adds one folder, named by its absolute path; a relative entry adds nothing, since a folder inside a repo is already trusted.

| Key | Purpose |
|-----|---------|
| `trusted_commands` | Private commands, trusted on this machine and never proposed to the public repo (a program with a rule stays under that rule) |
| `curl_domains` | Bare domain names (`example.com`) that curl may reach with any method, subdomains included |
| `mcp_blanket_servers` | MCP servers whose every tool is approved |
| `mcp_blanket_tools` | Individual MCP tools, by full name, that are approved |
| `trusted_script_dirs` | Extra folders whose Python, JavaScript, Perl, and batch scripts run without the AI check of their contents, which `NODE_PATH` and `PERL5LIB` may name, and where Write/Edit may create folders |
| `trusted_destination_dirs` | Extra folders outside the repo, beyond the built-in `~/Downloads`, that `cp`/`mv`/`ln`/`link`/`mkdir`, an `scp` to or from your own computer, `curl`, `unzip -n`, `ffmpeg -n` (a new media file, in the form the `rules.py` docstring gives) and Write/Edit may write to |
| `recoverable_delete_dirs` | Folders where a deleted file can be brought back, which widen where `rm` is approved (the `_rm_ok` docstring in `program_forms.py`); name each by its absolute or `~` path |
| `learned_sync_exclude` | Program and subcommand names never proposed to the public repo |
| `workflow_blanket_names` | Saved workflow names (`tool_input.name`) to approve |
| `trusted_marketplaces` | Plugin marketplaces, by name, whose installs and updates are approved (the `plugin_marketplace_call` docstring in `program_forms.py` gives the forms); the `config.py` docstring says when to list one |
| `trusted_ssh_hosts` | Your own computers, by host or `user@host`: a command `ssh` sends to one gets the decision a session there would get, and that computer's own copy of this plugin settles what this one can't (the `ssh_hosts.py` docstring says how), and `scp` may copy files between that computer and this one (the `_scp_ok` docstring in `program_forms.py`); the `config.py` docstring says when to list one |
| `auto_explain_repo` | Your local checkout of this repo; turns on [investigations](#investigating-prompts) of deferred calls that prompt, and the sessions that carry out [proposed rules](#proposed-rules) |
| `transcript_approval_general` | `off` (the default), `shadow`, or `on`: whether a call no `transcript_approvable.json` shape covers may run when you asked for it this turn ([Calls you ask for](#calls-you-ask-for)) |

### Environment variables

- `SAFE_COMPOUNDS_CONFIG_JSON=<path>` - override the config file location.
- `SAFE_COMPOUNDS_DISABLE_AI=1` - disable all Haiku fallbacks (kill-switch; used
  by the test suite).
- `SAFE_COMPOUNDS_TRUSTED_JSON=<path>` - use a JSON list as the trusted set
  verbatim (used by tests to pin behavior).
- `SAFE_COMPOUNDS_LEARNED_JSON=<path>` - override the location of the `curl` judge's store.
- `SAFE_COMPOUNDS_JOURNAL=<path>` - override the journal location.
- `SAFE_COMPOUNDS_LOG=<path>` - override the debug log location (`log.py`).
- `SAFE_COMPOUNDS_PROMPTS=<path>` and `SAFE_COMPOUNDS_LEDGER=<path>` - override the folder of calls that prompted (deferred calls wait beside it in `<path>-pending`) and the investigation ledger (`prompts.py`).
- `SAFE_COMPOUNDS_TRANSCRIPT_APPROVALS=<path>` - override the record of calls approved on your word (`transcript_approval.py`).
- `SAFE_COMPOUNDS_WORKTREES=<path>` - override the record of the worktrees each session made (`paths.py`).
- `SAFE_COMPOUNDS_NO_LAUNCH=1` - record no prompted call, and start no investigation or rule proposer (used by the test suite and `explain.py trace`).
- `SAFE_COMPOUNDS_REMOTE=1` - judge the command as one that runs on another computer (set by `ssh_hosts.py`).
- `SAFE_COMPOUNDS_OVER_SSH=1` - judge the command as work another computer will do here over ssh (set by `answer.py`).
- `SAFE_COMPOUNDS_NO_ASK=1` - ask no other computer about a command (set by `ssh_hosts.py` and used by the test suite).
- `SAFE_COMPOUNDS_NO_FLAG_LOOKUP=1` - ask no program whether a flag exists (used by the test suite).

The AI fallback uses `ANTHROPIC_HOOK_API_KEY` / `ANTHROPIC_API_KEY`, or Vertex
via `ANTHROPIC_VERTEX_PROJECT_ID`. With no credentials, AI calls return
"undecided" and the command falls through to a prompt.

## Proposed rules

When no rule covers a command - a program the hook doesn't recognize, run from outside a [trusted location](#trusted-locations), or a new subcommand of `npm`, `yarn`, `pip`, `pnpm`, `bun`, or `gh` - the AI judges that one call, and its verdict decides only that call (the `judge_command` docstring in `commands.py` says why).
The judge applies [Philosophy](#philosophy), and the hook appends the command, the verdict, and the judge's one-line reason to `~/.claude/safe-compounds-journal.jsonl`, a machine-local journal it never reads back.

`tools/sync_learned.py` turns the journal into proposed rules, and a second AI call looks for a dangerous command each one would approve.
A rule that passes counts as approved: the script starts a background Sonnet session for it, which follows [`carry-out-rule.md`](carry-out-rule.md) to a PR, as an investigation does with a rule you pick.
A rule you drop stays dropped.
The script needs `auto_explain_repo` in your config, and the script's docstring gives its steps, and what it does when a run fails.
As soon as the AI judges a command safe, the hook starts the script in the background through the `session-mgr` plugin.
Run **`/safe-compounds:sync-learned`** to propose rules on demand.

A rule takes the widest scope that keeps every form it approves read-only or surely reversible; [Rule or code](#rule-or-code) says where a proposed rule lands.

A name in your `trusted_commands` or `learned_sync_exclude` config is never proposed, as a program or a subcommand, so internal tool names stay out of the public repo.
The `curl` judge remembers its verdicts on this machine instead, per exact endpoint, as the `curl_judge.py` docstring explains.

## Calls you ask for

An irreversible call you asked for in the current turn runs without a prompt.
The global `CLAUDE.md` rule that a final act waits for you "unless he says to do it in that moment" is the standard, and the hook reads that moment from the session transcript just before the prompt would appear.

The hook checks such a call by one of two paths:

- **A listed shape**: an entry in `safe_compounds/transcript_approvable.json`.
  A shape joins the list by a data entry, which an investigation proposes with the `transcript-rule` verdict ([Investigating prompts](#investigating-prompts)).
- **The general path**: any other call that only talks to a server and prints, when `transcript_approval_general` in your [config](#configuration) is `on`.
  With `shadow`, it records each call it would approve and still prompts; `jq -c 'select(.verdict=="would-approve")' ~/.claude/safe-compounds-transcript-approvals.jsonl` lists them.

On either path the AI checks that your own words this turn authorize the call, and each approval runs once.
The [`transcript_approval.py` docstring](safe_compounds/transcript_approval.py) gives the entry format, which messages count, how explicit your words must be, the kinds of call the general path holds back, and every other check.
`tools/judge_eval.py --judge transcript` measures both paths' AI step against labeled cases.

## Investigating prompts

With `auto_explain_repo` set in your config, a call the hook defers that goes on to prompt you starts a background Sonnet session that investigates it.
That session follows [`investigate-prompt.md`](investigate-prompt.md): it judges the call's shape against [Philosophy](#philosophy), brings you its recommendation, and opens a draft PR when you pick a rule, or before you answer when you have nearly always taken recommendations of the same kind (document-authoring's `rule_decision.py` decides).
In the second case you decide once, on the finished PR, which waits for you to merge it.
When you answer first, the PR can merge without you: document-authoring's `send-confidence.md` says when under **Which sends go out on their own**, and the drainer's daily digest lists each one, where you can ask to undo it.
The session records its verdict in a ledger on this machine, so a repeat you already settled as a prompt starts nothing.
The `prompts.py` docstring says which calls are recorded, and the `tools/explain.py` docstrings say how a launch, a repeat, and the ledger work.
For a prompt that never passed through the hook's deferral, ask a session to follow `investigate-prompt.md` on that call.

## Adding a safe command

When a command prompted and you believe it is safe, check it against [Philosophy](#philosophy) first, including its standard for cloud and database CLIs.
One that passes goes where its form belongs:

| Case | Where to add |
|------|-------------|
| New tool that is read-only or surely reversible in every form, whatever its arguments | `TRUSTED_COMMANDS` in `trust.py` |
| A reviewed program's lone `--help` or `--version` | `HELP_OR_VERSION_PROGRAMS` in `approve.py` |
| A command, or a command and subcommand, that reads in every form whatever words follow, so `xargs` may append arguments to it | `READ_ONLY_FOR_UNSEEN_ARGS` in `approve.py` |
| A command that writes, yet nothing `xargs` could append to it does anything that can't be undone | `REVERSIBLE_FOR_UNSEEN_ARGS` in `approve.py` |
| A program safe only in some forms that [Rule or code](#rule-or-code) puts in data | Its rule in `tool_rules.json` (the `rules.py` docstring defines each key) |
| A program safe only in some forms that [Rule or code](#rule-or-code) puts in code | A rule in `CHECKERS` in `program_forms.py` |
| A subcommand, option, or config key of a program with a spec | Its entry, with a role where one applies, in `safe_compounds/specs/<program>.json` |
| New subcommand of gh/npm/etc. | The tool's `*_TRUSTED_SUBCOMMANDS` set in `commands.py` |
| A `gh api` or `glab api` write | A rule in that host's `GH_API_WRITES` or `GLAB_API_WRITES` in `commands.py` |
| A `glab` subcommand safe with some flags | An entry in `GLAB_COMMANDS` in `commands.py` |
| A block: this program, these subcommand words, this flag (or this `gh api` / `glab api` endpoint), use that form instead | An entry in `safe_compounds/blocks.json` (the `blocks.py` docstring defines each key) and a BLOCK case in the corpus that fires it; a program with a spec keeps its blocks in that spec as `"on_use": "block"`; a shape that reads more than words, flags and an endpoint is code in `enforce.py` |
| New read-only subcommand of a cloud, container, infrastructure, or database CLI | That tool's group or trusted set in `cloud.py` |
| Cloud or database subcommand safe only without certain flags | That tool's `guard` in `cloud.py` |
| Read-only flag on a cloud or database CLI | That tool's `value_flags` or `bare_flags` in `cloud.py` |
| `curl` to a new domain | `curl_domains` in your config |
| Private or company command, kept out of the public repo | `trusted_commands` in your config |
| A saved Workflow you always want to run | `workflow_blanket_names` in your config |
| A folder outside the repo to write to (the Configuration table says which commands may) | `trusted_destination_dirs` in your config |
| A folder where deleted files can be brought back | `recoverable_delete_dirs` in your config |

Look for a shared shape first.
A command of a shape that already has a table, a set, or a spec gets an entry there, and a reviewer reads one line of data.
A shape nothing holds yet gets a new home, data or code as [Rule or code](#rule-or-code) decides, built so the next command like it is an entry.

Judge the whole program in the same change.
List every subcommand and flag from its `--help` pages and its documentation, nested subcommands included, and judge each against [Philosophy](#philosophy).
Trust the program outright when every form passes, and otherwise write the rule for the subcommands and flags that do, with a comment that records why each remaining one prompts.
A later prompt for that program then means a form nobody reviewed, and the last fix left no gap.

A program judged for the first time also gets its flag-check decision in the same change, as the [`unknown_flags.py` docstring](safe_compounds/unknown_flags.py) describes.

A rule for a GitHub or GitLab action covers both hosts and every form of the command in the same change.
That holds for every kind of rule: an allow, a block, and an entry approvable on your word.
The forms include the `gh api` or `glab api` call, its field and `--input` spellings, and any first-class subcommand.
Say in the rule's comment which host or form has no counterpart or stays a prompt, and why.

For a change to the source, add a corpus case in `tests/corpus_def.py` for the new decision, then test and open a PR as [Tests](#tests) says.

### Rule or code

A program safe in only some forms gets a `tool_rules.json` rule when one approves no form beyond its safe ones; a rule that approves fewer forms than are safe is fine.
Two differences between the homes settle most cases:

- **Where a refusal goes.**
  A form a `tool_rules.json` rule doesn't pass goes to the AI judge (`is_unknown_command_safe` in `commands.py`) unless the rule says `"refused": "prompt"`, and a form a `program_forms.py` rule refuses prompts.
  A form that runs a program the hook hasn't judged, deletes, writes a file outside the folders the rule allows, or changes system or account settings must prompt, so a `tool_rules.json` rule that leaves such a form unpassed carries `"refused": "prompt"`.
  A rule that hands the program it runs to the hook's own judgment, as a wrapper and `ssh` to one of your own computers do, takes the decision the hook gives that program.
  A write outside those folders is on that list because writing to a shell startup or config file changes settings.
  Where the AI already judges a program for want of a rule ([Proposed rules](#proposed-rules)), a `tool_rules.json` rule without `"refused"` only approves some forms without a call; the proposed rules land there for that reason.
- **What the `tool_rules.json` keys can read.**
  Its keys read a subcommand in first place, a flag by name, every path argument, the paths inside an option's value (`paths_in_values`), and ffmpeg's existing input (`existing_inputs`) and new output file (`new_file_output`).
  A program's rule goes in code when its safe forms turn on more than the keys can read (the shape of a positional argument, what an option's value means beyond the paths in it, a program text to parse, or a live process lookup) and its other forms should prompt.
  When its other forms should still reach the AI judge, the rule stays in `tool_rules.json`, and a new key reads the extra form.

## Architecture

```
hook.py                  entrypoint / orchestrator (decision order)
answer.py                judges a command for the hook on another computer, which will do that work here over ssh
safe_compounds/
  shell.py               tokenizing, segment splitting, command-name extraction
  paths.py               cross-platform "is this path inside an allowed area?"
  trust.py               the trusted command set (base + config + settings)
  config.py              consumer config (domains, servers, commands, dirs)
  ai.py                  single Claude Haiku request impl (fallback classifier)
  standard.py            the Philosophy as the AI prompts state it
  learned.py             machine-local store of the curl judge's endpoints
  journal.py             machine-local journal of AI verdicts, read by the rule proposer
  prompts.py             records each deferred call and starts its investigation when it prompts
  transcript_approval.py approves an eligible call you asked for in the current turn
  transcript_approvable.json  the shapes it may approve
  session_mgr.py         finds sibling plugins' scripts, above all session-mgr's for background work
  rules.py               per-program rules from tool_rules.json
  scripts.py             node/python/perl/batch script safety analysis (deny-by-default)
  engine.py              the shape engine: judges a program by its spec in specs/
  specs/                 one JSON spec per program the engine judges (git)
  checks.py              the live-state checks a spec entry names
  tofu_tests.py          reads the test files a `tofu test` would load
  containers.py          `docker exec` of a database client in a local project's container
  commands.py            subcommand table (gh/npm/yarn/pip/pnpm/bun via a
                         spec table) + bespoke checkers (curl/sed/start/explorer/file ops/taskkill)
  cloud.py               specs for cloud/container/infrastructure/database CLIs,
                         whose subcommands run several words deep
  wrappers.py            finds the commands env/timeout/xargs/find -exec/... run
  wildcards.py           writes out wildcards that match only trusted-location files; quotes `find`'s fixed-start ones, the values of pytest's drop-only options and `node --test`'s negated classes
  unknown_flags.py       asks a program whether a flag exists, and blocks one it lacks
  procs.py               live Windows process-ancestry walk behind the taskkill and kill rules
  process_prompt.py      names what a refused taskkill would stop, for its prompt
  archives.py            unzip/tar/zip/zipfile checkers: which options and destinations pass
  program_forms.py       rules in code for programs safe in only some forms
  tasks.py               judges `schtasks /run` by what the task is registered to run
  ssh_hosts.py           judges a command `ssh` sends to one of your own computers, here and then there
  enforce.py             the BLOCK rules ("rewrite into a validatable form") that need code
  blocks.json            the BLOCK rules that are a program, subcommand words, a flag or an API endpoint
  blocks.py              reads blocks.json
  approve.py             per-segment trust decision
  evaluated.py           refuses text bash would run as code after reading the words, and lists the variables a command sets
  go_tests.py            go test/vet checker: which folders, options, and packages pass
  mcp.py                 MCP tool classification
  writes.py              Write/Edit handling
  curl_judge.py          AI judgment of a write-flagged curl to an untrusted host
  curl_files.py          which local files a curl writes
  workflow.py            Workflow tool classification
  worktree_tool.py       EnterWorktree / ExitWorktree classification
commands/sync-learned.md slash command to propose rules on demand
tools/sync_learned.py    rule proposer (after a SAFE verdict + on demand): journal -> a session per approved rule
tools/judge_eval.py      measures the command judge, or the transcript check, against labeled cases, with real AI calls
tools/spec_skeleton.py   generates a spec's skeleton from a program's help output
tools/explain.py         gives a call that prompted its investigation, or records it as a settled repeat; its ledger and trace
tools/taken_back.py      which earlier PRs' rules a merged PR took back, by running its changed examples on older merges
investigate-prompt.md    what an investigation session does
carry-out-rule.md        what a session does with a rule that is approved or cleared to go ahead
learn-from-decision.md   what a session does when Russell's answer changed the rule an investigation recommended
```

Each module's docstrings and comments hold the full rules for what it decides and why; read them before changing that module.

Git is judged by `engine.py` from its spec.
The other subcommand-shaped tools share one `check_subcommand_tool` engine driven by `SUBCOMMAND_SPECS` in `commands.py`, so a new such tool is a table entry (in `CLOUD_SPECS` in `cloud.py` for a cloud or database CLI).
Tools whose safety isn't subcommand-shaped stay as small purpose-built checkers.

One orchestrator (not two separate hook processes) preserves the block-then-
approve ordering, which the Write/Edit path depends on (a temp-named file
*inside* `.tmp/` must be allowed, not redirected).

## Tests

The `safe-compounds-test` workflow runs the full suite on every pull request that changes this plugin or any file other than Markdown, and again on `main` after the merge.
On your own machine, run the test files that cover what you changed, then the example commands for the program your change is about:

```
python -m pip install pytest
python -m pytest <test files for your change>
python -m pytest plugins/safe-compounds/tests/test_characterization.py -k <program>
```

`-k <program>` keeps the example commands whose names contain the program's name, so a change to the `rm` rules runs `-k rm`.
A change to shared parsing or to the order of decisions has no one program, so leave its example commands to the workflow.
Run each `pytest` command in one process, which leaves the machine's other cores free.

Then push, open a draft PR, and wait for the `safe-compounds-test` run with `gh pr checks <number> --watch` in the background.
Fix a failure and push again.
Ask for review once the run is green.

`tests/corpus_def.py` is the behavior spec: each case carries the decision the
hook must produce (`expect`). `test_characterization.py` runs the hook as a
subprocess (exactly how the harness invokes it) over the corpus and asserts each
decision; `test_units.py` covers the parsing/classification helpers. Everything
is hermetic - the autouse fixture in `tests/conftest.py` keeps every test off
this machine's `~/.claude` files and the AI, with the trusted set pinned (generated from `trust.py` at
test time, so it can't drift), config from a fixture, temp working dirs.

## Requirements

- Python 3 on `PATH` (the harness runs `python "${CLAUDE_PLUGIN_ROOT}/hook.py"`).
- The `session-mgr` plugin, to start the [investigation sessions](#investigating-prompts) and the [rule proposer](#proposed-rules).
