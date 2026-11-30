# rrrutledge-claude-code-plugins

This repo contains Claude Code plugins, the most actively maintained of which is
**safe-compounds** - a `PreToolUse` hook that auto-approves Bash commands it can prove
are safe.

## Engineering principle: deterministic logic goes in Python

Wherever a plugin's behavior can be fully specified in advance, write it as a Python script,
not prose an AI re-derives each run or a PowerShell one-liner. A script is cheaper, faster,
and testable; AI judgment is reserved for the steps that genuinely need it (see the
drainer's `poller-core.md` for the canonical split between what's code and what's a single
batched AI call per cycle).

**Classify every step before writing a skill's markdown.**
When authoring, moving, or editing a skill, list each step it performs and mark it script or Claude session, by the test in the `authoring-rules` rule "Skill prose carries only the steps that need the running Claude session".
The classification covers every step, including steps carried over unchanged from an existing skill and steps the request or brief never mentions.
A brief that names some steps as scriptable has given a sample, and that test sets the boundary.

---

## Contributing

**Patch version bumps happen automatically on merge - don't bump for an ordinary fix.** A
workflow (`.github/workflows/version-bump.yml`, `scripts/auto_bump_version.py`) runs on push to
`main` and patch-bumps any plugin whose files changed but whose version didn't already move in
that push.

**A minor or major bump is still your call, made in the PR.** When a change is a new feature or a
breaking change rather than a fix, bump the `version` field in that plugin's
`.claude-plugin/plugin.json` yourself (e.g. `1.3.14` → `1.4.0`) in the same PR - the auto-bump
only ever increments the patch digit, and it leaves a plugin alone if its version already moved
in the push, so a manual bump you make is never double-bumped.

---

## safe-compounds - How It Works

### Core philosophy

Two things are "safe" and get auto-approved:

1. **Read-only** - can't change anything (`ls`, `git status`, `gh pr list`, `curl` GET).
2. **Surely reversible** - the effect can be undone cheaply (commit → revert, PR → close,
   branch → delete, label → delete).

Everything else falls through to a normal permission prompt. The hook is
**deny-by-default**: it approves from an allowlist of known-safe forms, not by trying to
enumerate everything dangerous.

For cloud, container, infrastructure, and database CLIs, which reach live systems, safe means looking, as the `cloud.py` docstring defines it.

### Three outcomes

| Decision | Meaning |
|----------|---------|
| **ALLOW** | Auto-approved - safe. |
| **PROMPT** | Silent - Claude Code's normal flow asks the user. |
| **BLOCK** | Denied *with a corrective message*. Not "forbidden" - the form can't be statically validated, or it always has a better equivalent. The message asks for that equivalent form (e.g. move complex bash into a `.tmp/` Python script, use the Write tool instead of `>`). |

### Decision pipeline (`hook.py`)

For every Bash call, the steps judge the text `rewrite_for_judging` returns: the command with comments removed and each backgrounding `&` written as `;`.
`rewrite_for_judging` also reports whether it is unsure how bash reads the command (its docstring lists the cases), and an unsure command that step 1 leaves unblocked → **PROMPT**.

1. `enforce_bash()` - if the *form* is unvalidatable (heredoc, output redirection, `$()`,
   3+ pipes, loops, a `cd`/`pushd`/`popd` to another folder with more commands after it anywhere in the command, etc.) → **BLOCK** with rewrite instruction.
   It also BLOCKs a shell script run directly or through `bash`/`sh` (shell scripts can't be safety-checked; the message asks for a `.tmp/` Python script), a batch file (`.cmd`/`.bat`) directly in a `.tmp` folder, where Claude writes its own scripts, with the same Python rewrite message, an unbounded `find` from `/`, a drive root, or home, which walks the whole
   disk for hours, and any `sed` in-place flag (`-i`, `--in-place`), which rewrites a file with no undo, and any command naming a saved tool result or chat attachment under `~/.claude`, which Claude Code prompts on regardless, so the block asks for a `.tmp/` script that opens the path itself.
   Running PowerShell from Bash (`pwsh` or `powershell`, any letter case, with or without `.exe`) is BLOCKed with a redirect to bash commands or a `.tmp/` Python script, because the hook can't check what a PowerShell command does.
   The one form approved is `powershell -NoProfile -Command "[System.Environment]::GetEnvironmentVariable('NAME')"`, optionally with a `'User'`, `'Machine'`, or `'Process'` scope.
2. Split compound command (`a && b | c`) into segments.
   A `<(...)` that is a plain positional argument of a bare command that only reads its file arguments is split out so its inner commands are judged as their own segments, leaving `/dev/fd/63` in the outer one.
   Every other `<(...)` or `>(...)` adds a segment nothing trusts, so the call prompts.
   The trust check opts in with `split_segments(judged, process_substitution=True)` on the rewritten text; the text detectors in `enforce.py` keep the default, which leaves `<(...)` text in place, so a new caller in the trust path must pass the flag.
3. For each segment: `is_segment_trusted()`. If any segment fails → **PROMPT**.
   A batch file (`.cmd`/`.bat`) always fails this check, because `&` chains, `%`-expansion and `call` hide what it runs, even in a `trusted_script_dirs` folder; step 1 has already BLOCKed a scratch one Claude wrote.
4. All segments trusted → **ALLOW**.

### Allow mechanisms - from simplest to most complex

#### 1. Base trusted command names (`trust.py` - `TRUSTED_COMMANDS`)

A Python set of ~60 command names (`git`, `gh`, `npm`, `ls`, `rm`, `touch`, etc.).
Being in this set means the *name* is recognized; it does NOT auto-approve all
subcommands - each tool with subcommands has its own checker (see below).

A name is trusted as written bare (`git`) or as a full path into a folder only an administrator can write; `is_admin_only_program` in `paths.py` holds that folder list and why each one qualifies.
A path anywhere else prompts, because anything running as the user can drop a file there under any name, so a downloaded binary called `git` would otherwise pass as git.
Script files (`CONTENT_CHECKED_SUFFIXES` in `approve.py`) skip this folder rule and go to their own checkers instead.
A bare name runs whatever copy PATH finds first, so a segment that sets PATH itself prompts.
A writable folder already on PATH is an accepted risk: anything that can plant a file there can already edit the shell profile.
A wrapper, a command that runs another program named in its arguments, is judged by that program instead of its own name (§3).

**To add a new bare command**: add its name to `TRUSTED_COMMANDS` in `trust.py`.
Use this for a command with no subcommands to judge, or one of the git/gh/npm family whose
checker in `commands.py` validates its subcommands; cloud and database CLIs get a spec in
`cloud.py` (§2).

#### 2. Subcommand-based allows (`commands.py` - `SUBCOMMAND_SPECS`)

Tools like `git`, `gh`, `npm`, `yarn`, `pip`, `pnpm`, `bun`, `schtasks`, `wmic` are
evaluated by a **declarative spec engine**.
A spec in `commands.py` has:

- **`trusted`** - set of always-approved subcommands (read-only or reversible writes).
- **`conditional`** - subcommands approved *unless* a destructive flag is present.
  Example: `git tag` is approved unless `-d`/`--delete` appears;
  `git reset` is approved unless `--hard` appears.
  `git push` has a special: a force push (`--force`, `-f`, `--force-with-lease`, `+ref`) is BLOCKed
  with an instruction to make a new commit instead, and a branch delete (`--delete`, `-d`, `:ref`)
  is approved only for a non-protected branch that still exists locally (re-pushing it undoes the delete).
- **`specials`** - dict of `{subcommand: callable}` for one-off custom logic
  (e.g. `git checkout`, `git clean`).
- **`category`** - a string key for the AI/learned fallback (see §5 below).

**To allow a new git/gh/npm/etc. subcommand**: add it to the appropriate
`*_TRUSTED_SUBCOMMANDS` set in `commands.py`. If it's safe only without certain flags,
add it to the `conditional` dict with the blocking flags.

**Cloud, container, infrastructure, and database CLIs** have their specs in `cloud.py`, which joins them into `SUBCOMMAND_SPECS`.
The specs decide every call to these tools, with no AI fallback: a learned or configured name, an `.exe` spelling, and a wrapper such as `timeout` or `env` all lead to the same rules.
The `cloud.py` docstring states what these specs approve, which forms always prompt, and what the spec keys mean.

#### 3. Argument/path-based allows (`commands.py`, `archives.py`)

Some commands are approved based on their *arguments*, not just their name:

- **`curl`** - approved to `localhost:*` or configured trusted domains (any method);
  approved anywhere for reads (no write flags like `-X POST`, `-d`, `--data`).
  To add a trusted domain: add to `curl_domains` in `~/.claude/safe-compounds-config.json`.
  A write-flagged curl to any other host is judged by the AI (`curl_judge.py`), because many search APIs take their query as a POST body.
  The judge reads the command plus the host's front page, fetched with an anonymous GET of the origin root only (public hosts, no redirects), quoted as untrusted data.
  Only a narrow shape reaches the judge: one URL, POST, literal `-d` bodies, harmless flags and headers.
  File bodies, uploads, redirects, proxies, credentials, shell expansion, extra targets, other methods, a non-public host, an overlong command, or AI off or without credentials fall through to the prompt without a network or AI call.
  A SAFE verdict is remembered per exact URL plus the body with its numbers masked, in the learned store on this machine only (see "Learned → source promotion").
- **`cp`, `mv`, `touch`, `ln`, `chmod`** - approved when the destination path is within
  the current git repo (CWD, git worktree, or `settings.json` allowed-edit paths),
  `~/.claude/plugins/`, or any `.tmp` directory
  anywhere on disk (not just the current repo's) - `.tmp/` is always scratch space,
  regardless of which repo it's under.
  `cp`, `mv`, and `ln` may also write to a trusted destination dir (`~/Downloads` plus `trusted_destination_dirs`).
- **Write/Edit tools** - approved inside the current git repo, any `.tmp/`, or a `settings.json` allowed-edit path.
  A trusted destination dir is approved only for a file that doesn't exist yet, because an overwrite outside git can't be undone, so an existing file there prompts.
  Creating a non-dotfile directly in the home folder or a drive root is BLOCKed, with an instruction to use `.tmp/` or a git repo, because a scratch file written there is almost always one whose intended directory was lost.
  Editing a file that already exists there prompts.
  Creating a file in system temp (the OS temp dir or `/tmp`) that no allow rule above covers is BLOCKed with an instruction to use `.tmp/`.
  Claude Code's own area there, which holds the session scratchpad, is exempt from this block (`claude_temp_dirs` in `paths.py` defines it).
- **`unzip`, `tar`, `zip`** (`archives.py`) - listing and testing an archive is approved anywhere.
  Unpacking and creating are approved in the destinations listed for `cp` above, and overwriting there is allowed, as it is for `cp`.
  Creating takes inputs from the locations `cp` may read its sources from (`_source_allowed` in `commands.py`).
  A trusted destination dir is the exception: it takes only `unzip -n` (never overwrite), because the command doesn't show which files an archive would replace.
  Each tool has an allowlist of options, so an option that deletes originals, runs another program, or lets an archive write outside the chosen folder prompts, as do a `$` expansion and an `export` of a variable these tools read options from.
  These checkers outrank a learned or configured `unzip`, `tar`, or `zip` entry.
- **Copy and archive sources** - a source that could take in a credential folder (`SENSITIVE_READ_DIRS` in `paths.py`) prompts: the folder itself, a file inside it, a folder above it, or a glob that could match it.
- **Wrappers** (`wrappers.py`) - `env`, `timeout`, `xargs`, `exec`, `command`, `nohup`, `nice`, `time`, and `find -exec` are judged by each command they run, found by stepping over the wrapper's own options, through any nesting.
  An option outside that wrapper's allowlist in `wrappers.py` prompts, since it can hide where the command starts or move the folder it runs in.
  Under `xargs` and `find -exec`, which add arguments the hook can't see, only a read-only command (`READ_ONLY_FOR_UNSEEN_ARGS` in `approve.py`) is approved.
  A command given a variable through `env` prompts, as a variable set before a plain command is blocked.
  `find`'s own file-writing actions (`-fprint`, `-fprintf`, `-fls`) prompt.
  A shell (`bash`, `sh`, ...), `source`, or a runner whose options the hook doesn't read (`winpty`, `sudo`, `stdbuf`, ...; `SHELLS` in `wrappers.py`) prompts, even when learned, since what it runs can't be judged; a shell running a script file is BLOCKed in step 1.
  A `case` statement prompts, since its arms run commands on the same line.
- **Paths with `..`** - the Write/Edit check and the redirection-target check (`is_output_redirection_safe` in `commands.py`) resolve `..` first, so `.tmp/../x` is judged where it lands.
- **`sed`** - approved for read-only use; `enforce_bash()` BLOCKs an in-place flag before this check runs (see the decision pipeline).

#### 4. AI inspection + learned store (`commands.py` - `_ai_learn`, `learned.py`)

When a subcommand of a tool with a `category` (§2) isn't in any static allowlist, the hook asks Haiku:
> "Is `{tool} {subcommand}` a safe, legitimate software development operation?"

If Haiku says SAFE, the approval is **persisted** to
`~/.claude/safe-compounds-learned.json` under the appropriate category key - so the
prompt never appears again for that command on this machine.

Same process for unknown top-level command names (outside `TRUSTED_COMMANDS` and the
`cloud.py` specs): Haiku is asked whether the CLI tool name is a safe dev/productivity tool.
A bash reserved word (`if`, `then`, `case`, ...; `SHELL_RESERVED_WORDS` in `commands.py`) is never asked about or learned, because a learned one would approve whatever command follows it, and one already learned or configured prompts.
The tests run with the AI off and the learned store in a temp file (the autouse fixture in `tests/conftest.py`), so no test reads or writes this machine's store.

A PowerShell name (`pwsh` or `powershell`, any letter case, with or without `.exe`) is the exception here and in §5: it is judged by the environment-variable check in step 1 alone, so any other PowerShell command prompts.

#### 5. User settings.json allows (`trust.py`)

Commands matching `Bash(command-name)` in `permissions.allow` in your `settings.json`
are automatically pulled into the trusted set, except a PowerShell name (see §4).

#### 6. Workflow tool scripts (`workflow.py`)

A saved workflow (`.claude/workflows/` or built-in) is blanket-trusted by name via
`workflow_blanket_names`. An inline/dynamic script instead gets AI-judged fresh on every
run (`scripts.ask_ai_about_workflow_script`) against the prompts it hands to `agent()` -
the only thing such a script can actually do. DANGEROUS blocks with a reason; otherwise
it prompts as usual. See the docstrings in `workflow.py`/`scripts.py` for the full
reasoning.

#### 7. EnterWorktree / ExitWorktree tool calls (`worktree_tool.py`)

Creating a new worktree (no `path` given) is always approved.
It's the EnterWorktree equivalent of `git worktree add` under `.claude/worktrees/`, already a trusted git subcommand, so it always lands in the trusted convention.

Switching into an *existing* worktree (`path` given) is always denied instead of approved, no matter where that path lives.
Claude Code enforces its own permission-root confirmation on any explicit-`path` EnterWorktree call, independent of any hook decision: moving the session's working directory, write access, and project config counts as a permission-root change, and per Claude Code's docs only `bypassPermissions` mode suppresses that prompt - approving the call would buy nothing, since the harness asks regardless.
So the denial redirects the model to work the existing worktree without relocating into it - `git -C <path> <command>` for git operations, absolute paths under it for Read/Write/Edit and other file tools - neither of which touches the permission root, so neither prompts.
A path outside `.claude/worktrees/` gets an extra first step in that same message: move it into convention with `git worktree move` (already a trusted git subcommand, preserving the branch and any uncommitted work), then work on it directly the same way, rather than retrying EnterWorktree.
The one gap: a command that needs its own working directory to actually *be* the worktree (e.g. an `npm` script relying on relative paths) can't be expressed as `-C` or an absolute path, and still needs a real relocation - which still costs the one click.

ExitWorktree takes no path - it only ever acts on the one worktree the current session entered via EnterWorktree, tracked internally by the harness rather than supplied by the model.
`action: "keep"` is always approved (nothing is deleted).
`action: "remove"` mirrors `git branch -d`: the tool itself refuses when the worktree has uncommitted files or commits that never landed on the original branch, so a plain remove is approved.
`discard_changes: true`, which forces the removal through and knowingly throws away unsaved work, is BLOCKed with a redirect: leave with `keep`, then `git worktree remove` (a trusted git subcommand that refuses a worktree holding uncommitted files), then delete the branch.
A squash merge makes the tool see the branch's commits as unmerged.
`git worktree remove` checks only for uncommitted files, so the commits-landed check comes from `gh pr view` showing the PR MERGED before a `git branch -D`.
`git worktree remove --force` (or `-f`) is BLOCKed too, with "commit, push, and finish the merge" as the way to make a plain remove succeed, because it deletes untracked files no reflog can restore.
`git branch -D` is approved, since the deleted branch's commits remain in the reflog.

### Learned → source promotion (`tools/sync_learned.py`)

At **session end** (and on-demand via `/safe-compounds:sync-learned`), learned approvals
are promoted back to the plugin source via a GitHub PR on a rolling branch
`safe-compounds-learned`. The sync:
- Inserts newly learned names into the correct set literals in `trust.py` / `commands.py`.
- Excludes anything in `trusted_commands` or `learned_sync_exclude` in the config
  (private/company-specific commands), and every command name `archives.py` has a checker for.
- Excludes the names of tools with `cloud.py` specs, which those specs decide.
- Promotes only the command and subcommand names it has a target set for, so the `curl` judge's remembered endpoint verdicts stay local.
- Is idempotent and best-effort (failures never disrupt session end).

### Config file

`~/.claude/safe-compounds-config.json`:

| Key | Purpose |
|-----|---------|
| `trusted_commands` | Private commands - trusted locally but never synced to the PR |
| `curl_domains` | Trusted domains for curl (e.g. `atlassian.net`) |
| `mcp_blanket_servers` | MCP server names to blanket-allow |
| `trusted_script_dirs` | Extra folders whose Python and JavaScript scripts run without the AI check of their contents (the built-in folders and how an entry's path resolves: the safe-compounds README's Configuration section) |
| `learned_sync_exclude` | Learned commands to exclude from PR sync |
| `workflow_blanket_names` | Saved workflow names (`tool_input.name`) to blanket-allow - never matches an inline/dynamic script, which is instead judged fresh each run by the AI content check in `workflow.py` |
| `trusted_destination_dirs` | Extra trusted destination dirs outside the repo, beyond the built-in default (`~/Downloads`); §3 says which commands may write there |

---

## Typical workflow: adding a new safe command

**Scenario:** A command required a manual prompt, and you believe it's safe.

1. **Identify the command form** - is it a bare command, a subcommand of an existing
   tool, a `curl` to a specific domain, or a file op?

2. **Choose the right mechanism:**

   | Case | Where to add |
   |------|-------------|
   | New bare tool with no subcommands to judge | `TRUSTED_COMMANDS` in `trust.py` |
   | New subcommand of git/gh/npm/etc. | Appropriate `*_TRUSTED_SUBCOMMANDS` set in `commands.py` |
   | New read-only subcommand of a cloud, container, infrastructure, or database CLI | That tool's group or trusted set in `cloud.py` |
   | Subcommand safe only without certain flags | `conditional` dict in the tool's spec in `commands.py`; for a `cloud.py` tool, its `guard` |
   | Read-only flag on a cloud or database CLI | That tool's `value_flags` or `bare_flags` in `cloud.py` |
   | `curl` to a new domain | `curl_domains` in `~/.claude/safe-compounds-config.json` |
   | Private/company command (don't want in public PR) | `trusted_commands` in `~/.claude/safe-compounds-config.json` |
   | A specific `/code-review`-style Workflow you want to always run | `workflow_blanket_names` in `~/.claude/safe-compounds-config.json` |
   | Writing to a specific dir outside the repo (see §3 for which commands may) | `trusted_destination_dirs` in `~/.claude/safe-compounds-config.json` |

3. **Apply the safety test** in "Core philosophy" - an operation that passes it belongs
   in the allowlist.
   An operation that fails it, or is unknowable, remains a manual prompt.

4. **Run tests** and **open a PR** - allowlist changes are promoted via the normal git
   workflow.

---

## Key files

| File | Role |
|------|------|
| `plugins/safe-compounds/safe_compounds/hook.py` | Entry point - orchestrates the decision pipeline |
| `plugins/safe-compounds/safe_compounds/trust.py` | `TRUSTED_COMMANDS` + learned/settings integration |
| `plugins/safe-compounds/safe_compounds/commands.py` | Per-tool safety checkers (cloud and database tools are in `cloud.py`, archive tools in `archives.py`) + `SUBCOMMAND_SPECS` |
| `plugins/safe-compounds/safe_compounds/archives.py` | `unzip`/`tar`/`zip` checkers (see §3) |
| `plugins/safe-compounds/safe_compounds/cloud.py` | Subcommand specs for cloud, container, infrastructure, and database CLIs |
| `plugins/safe-compounds/safe_compounds/wrappers.py` | Finds each command a wrapper (`timeout`, `env`, `xargs`, `find -exec`, ...) runs, so it is judged on its own |
| `plugins/safe-compounds/safe_compounds/enforce.py` | Bash form validation + block messages |
| `plugins/safe-compounds/safe_compounds/learned.py` | Machine-local learned store read/write |
| `plugins/safe-compounds/safe_compounds/workflow.py` | Classifies Workflow tool calls: `workflow_blanket_names` for saved workflows, AI content check for inline scripts |
| `plugins/safe-compounds/safe_compounds/writes.py` | Write/Edit decisions: the blocked `~/.claude` dirs, `.tmp/` and repo allows, trusted destination dirs, and the home-root and system-temp creation blocks |
| `plugins/safe-compounds/safe_compounds/worktree_tool.py` | Classifies EnterWorktree (approved only when creating fresh with no path; any explicit path is denied with a redirect to work the worktree directly via `git -C`/absolute paths instead - see §7) and ExitWorktree (`keep` and plain `remove` approved, `discard_changes` denied with a redirect to `keep` plus `git worktree remove`) tool calls |
| `plugins/safe-compounds/tools/sync_learned.py` | Promotes learned approvals to a GitHub PR |
| `plugins/safe-compounds/safe_compounds/config.py` | Config file schema + loader |
