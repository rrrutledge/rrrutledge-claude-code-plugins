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
   `git status`, `gh pr list`, a GET request).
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
Two exceptions approve outside the allowlist: what happens in a [trusted location](#trusted-locations), approved by where it sits, and a call you asked for in the current turn ([Calls you ask for](#calls-you-ask-for)).

Cloud, container, infrastructure, and database CLIs reach live systems, so for them safe means looking, plus the local setup named in the [`cloud.py` docstring](safe_compounds/cloud.py).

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

- **A temp folder anywhere on disk**: a `.tmp` folder anywhere, `jobs` inside a `.claude` or `.claude-*` config folder (`~/.claude/jobs`, `~/.claude-backup/jobs`), and system temp (`%TEMP%`, `/tmp`, `CLAUDE_CODE_TMPDIR`) with Claude Code's scratchpad inside it.
  On Windows, `/tmp/...` is read as the user temp folder, where Git Bash mounts it.
  What lands there is throwaway.
- **Any Git work tree**, outside its `.git` folder, wherever it sits on disk: whatever is worth keeping there goes into Git, so the rest of the tree is disposable.
  A work tree whose top is the home folder, a folder above it, or a drive root doesn't count, since it would cover everything.

A Write/Edit or `mkdir` that would create something new directly in home or a drive root is BLOCKed, even when its path lands in a trusted location; the `stray_root_entry` docstring in `paths.py` gives the reason and the exempt paths.

Every check that decides by where a path sits uses this one definition (`is_in_trusted_location` in `paths.py`, with the comment above it), then adds or removes places by its own rule:

- **Writes also take the working directory**: every command and tool that writes a file, `git diff --output` included (the `_dest_allowed` docstring in `commands.py` lists the places).
- **`rm` prompts on repo-sized deletes**: outside the working directory, a delete that could take a repo, `.git`, or a temp root with it prompts (`_rm_ok` and `_deletable` in `program_forms.py` list the cases).
  A wildcard that the wildcard rule below leaves unapproved passes only in the form the `_rm_ok` and `_one_match` docstrings describe.
- **`rm` passes where deletes are recoverable**: in a `recoverable_delete_dirs` folder from your [config](#configuration), an `rm` that removes only files is approved even outside a trusted location (the `_rm_ok` docstring gives the flags and the paths that still prompt).
- **Your own linked worktrees take more**: a session may delete the whole `.tmp` folder of a linked worktree (`git worktree add`) it is working in, or one it or its subagents made.
  That delete still prompts in a main checkout or another session's worktree.
  The hook records each worktree a session makes with `git worktree add` or a named `EnterWorktree`; one made another way, by a script or a subagent's own isolation, counts only while the session works in it.
  `git clean -f` still prompts in your own linked worktrees, since it also deletes ignored files such as `.env`.
- **Only a trusted location makes repos**: `git init`, `git clone` and `git worktree add` make a repo only in the working directory or a trusted location, and a `.git` git didn't make, or one in `~/Downloads`, marks no work tree (`git_work_tree_top` in `paths.py`).
- **A wildcard is judged by what it matches**: when every file an unquoted `*` or `?` word matches is in a trusted location, a call that would prompt as written is approved if the same call naming each file is; a quoted wildcard or `{a,b}` list given to `node --test`, which expands it itself, is read the same way, each item of the list on its own (the `wildcards.py` docstrings and `_node_test_target_is_trusted` in `scripts.py`).
  `rm dir/*` also counts as deleting `dir`, so `rm -rf .tmp/*` is judged as deleting `.tmp`.
  `find` also takes some wildcards by their spelling alone, and a script that runs unread takes them in its arguments whatever they match, as [What it does](#what-it-does) says.
- **Whole-tree `git checkout .` passes in a trusted location**: `git checkout .` and `./` (including `--ours`/`--theirs`) approve when the folder the call acts in, moved by `-C`, is a temp folder or a git work tree, as `git reset --hard` does; `:/` and any other folder still prompt, and `--ours`/`--theirs` there are blocked (`allowed_in_trusted` in the `engine.py` docstring).
- **A link is judged where it lands**: a write or run through a link a repo carries counts as outside the repo when the link points outside it; `rm` judges the link itself, since that's what it removes.
- **`export NODE_PATH=<folder>` keeps `node` calls readable**: a single `NODE_PATH` folder in a trusted location, full or relative, only adds a place node looks for modules, so it adds no code from outside a trusted location (`_is_node_path_in_trusted_location` in `shell.py`; [What it does](#what-it-does) covers other exports).
- **Write/Edit redirects temp-named files**: a temp-named file in a work tree is redirected into `.tmp/`, and writes to a `.claude` or `.claude-*` config folder's `jobs` (`~/.claude/jobs`, `~/.claude-backup/jobs`) are BLOCKed, since Claude Code confirms writes under its config folder itself.
  A background job's `tmp` folder under a `.claude-*` config folder (`~/.claude-backup/jobs/<id>/tmp`) is approved, as the scratch folder jobs are told to use (`writes.py`, `is_within_alt_job_tmp_dir` in `paths.py`).

Downloaded or unzipped files can land in a trusted location and then run unread; that is an accepted cost of not prompting there.

## Three decisions

For each tool call the hook produces one of:

- **ALLOW** - auto-approve (read-only or surely-reversible).
- **PROMPT** - add no decision and let Claude Code's normal permission flow ask you.
  This is the default for anything not provably safe, a script or Workflow the AI judges unsafe included; Claude is told the judge's reason.
  Your allow rules in settings still apply to a call that prompts, so any allow rule matching it runs it, even a script the AI judged unsafe.
  The exception is a refused `taskkill /PID` whose targets the hook can describe: the hook returns an `ask` decision, so the prompt can name what the call would stop (the [`process_prompt.py` docstring](safe_compounds/process_prompt.py)), and that prompt appears even when an allow rule matches.
  The `describe_taskkill` docstring in `commands.py` says which calls are described.
  A call that would prompt can run instead when your own words in the current turn asked for it ([Calls you ask for](#calls-you-ask-for) says which calls).
- **BLOCK** - deny *with a corrective message*. A block does **not** mean
  "forbidden". It means the hook asks for a different call: an equivalent form it
  can validate when the command's safety can't be statically determined -
  e.g. move complex bash into a `.tmp/` Python script (which it can read and
  check), or use the Write tool instead of `>` redirection - or a corrected one
  when the call would fail as written ([nonexistent flags and commands bash can't parse](#what-it-does)).
  A block overrides your allow rules, so it is kept for those two cases.

## What it does

- **git** - judged by its spec, as [Programs with a spec](#programs-with-a-spec) describes.
  The `remote_branch_held` docstring in `checks.py` says which remote branch deletes are approved, your own pushed work among them, so a branch you renamed or rewrote can be cleaned up.
  `git reset --hard` with no target or `HEAD` is approved in the working directory or a trusted location, since it discards only uncommitted changes in a tree whose committed work is in Git, and the `work_tree_discard` docstring gives the rest.
  In a clone that lives wholly in a temp folder, `reset --hard` to any commit, `checkout -f`, `switch -f` and `--discard-changes`, `tag -d`, and `clean` are approved, since all they can lose is throwaway (the `throwaway_clone` docstring in `checks.py` says which repositories count).
- **Bash** - splits a compound command (`a && b | c & d`) into segments and approves
  it only if *every* segment is trusted or a recognized-safe form: `git` as its spec allows, read-only/reversible `gh`,
  `curl` with no write flag to any URL, or with any method when every target is localhost or a configured domain (the `is_curl_safe` docstring), package-manager installs,
  `cp`/`mv`/`touch`/`ln`/`mkdir` writing in the working directory or a [trusted location](#trusted-locations) (`cp`/`mv`/`ln`/`mkdir` also trust `~/Downloads` as a
  destination by default, plus any dirs in `trusted_destination_dirs`),
  `unzip`/`tar`/`zip` (see `archives.py`),
  `start`/`explorer` opening a viewable file, a folder, or a web URL,
  and a Chromium-family browser opening a window on a web URL or a local viewable file (the `is_browser_open_safe` docstring).
  Each check that judges a program by its words reads the segment with its redirections taken out, wherever they stand, so it judges the program and arguments bash runs (the `find_redirections` docstring in `shell.py`).
  A program with a rule in `tool_rules.json` or in `CHECKERS` in `program_forms.py` is judged by that rule, even when `trusted_commands` config or settings.json names it; [Rule or code](#rule-or-code) says which home a program's rule takes and where a form it refuses goes.
  A copy or archive source that could take in a credential folder (`SENSITIVE_READ_DIRS` in `paths.py`) prompts: the folder itself, a file inside it, a folder above it, or a glob or brace group that could match it.
  A wrapper (`env`, `timeout`, `xargs`, `find -exec`, ...) is judged by each command it runs, through any nesting, as the `wrappers.py` docstring describes; an option outside that wrapper's allowlist prompts.
  The exception is `env -C <dir>` (or `--chdir`) running `python` or `node` on a script that, looked up from `<dir>`, sits in a [trusted location](#trusted-locations) or another trusted script folder, or running `pytest` (or `python -m pytest`) when `<dir>` is a trusted location and the run would be approved from there (the `is_env_chdir_safe` docstring in `scripts.py`).
  `env -C <dir> git`, and a `python` or `node` script under `env -C` with `..` in the folder or script path, are BLOCKed with the form to use instead (the `detect_env_chdir_rewrite` docstring in `enforce.py`).
  Under `xargs` and `find -exec`, which add arguments the hook can't see, only a command that reads in every form is approved: one that starts with an entry of `READ_ONLY_FOR_UNSEEN_ARGS` (`approve.py`, where its comment gives the standard), run by its name rather than a path into a trusted location.
  Input fed through a redirection is unseen too (the `Redirection.feeds_input` docstring in `shell.py` says which), so only a command that starts with an entry of that set takes it, or a subcommand its spec marks `takes_stdin`, such as `git commit`.
  A command given a variable through `env` prompts, under any wrapper, apart from the `GIT_DIR` BLOCK below and a `python` or `node` script that runs unread from a trusted script folder given only variables outside the code-loading set (`PATH`, `NODE_*`, `LD_*`, `PYTHON*`, `GIT_*` and the other names in `CODE_LOADING_VARIABLES` and `CODE_LOADING_PREFIXES` in `approve.py`), since no interpreter reads such a variable and it reaches only that trusted script (the `is_run_trusted` docstring).
  `env` and `export` may also give it four of this plugin's own settings at the one value that turns something off: `SAFE_COMPOUNDS_DISABLE_AI=1`, `SAFE_COMPOUNDS_NO_LAUNCH=1`, `SAFE_COMPOUNDS_NO_FLAG_LOOKUP=1` and `SAFE_COMPOUNDS_LOG=/dev/null`, since the script then does less than it would without them (the `is_switch_off_setting` docstring); every other `SAFE_COMPOUNDS_*` setting prompts.
  `env` may also give that script a `PATH` whose folders are each admin-only, already on the session's `PATH`, or in a [trusted location](#trusted-locations), and may set `HOME`, `USERPROFILE`, `APPDATA` or `LOCALAPPDATA` to one folder in a trusted location (the `is_checked_folder_assignment` docstring gives the forms).
  A command chooses the order of the `PATH` folders it names, so a program in a folder you can write to can win over a system program of the same name.
  A `python` or `node` script that runs unread and is given a `GIT_DIR` naming a checkout's git folder, with no other variable beside it, is BLOCKed with a request to run it as `env -C <checkout>` (the `detect_git_dir_script` docstring).
  A later `python` or `node` call stays readable after an `export` in the same command when every name it sets is outside that code-loading set and its value is literal text, or the export is the [`NODE_PATH` form](#trusted-locations); any other way of setting a variable or changing folder leaves the call unread (the `only_harmless_exports` docstring).
  The four switch-off settings above also pass in an `export` (the `is_switch_off_setting` docstring).
  Four `PYTHON*` names also pass in an `export`, since each only changes how python prints or caches: `PYTHONIOENCODING` with a plain encoding name, and `PYTHONUTF8`, `PYTHONUNBUFFERED` and `PYTHONDONTWRITEBYTECODE` set to `0` or `1` (the `is_inert_python_setting` docstring).
  `find`'s own `-delete` and file-writing actions (`-fprint`, `-fprintf`, `-fls`) prompt, by its rule in `program_forms.py`.
  An unquoted `*` or `?` word given to `find` is judged as if quoted when its first character settles that no file it matches could be read as an action.
  The word is read with its quotes and known variables applied; the `quote_fixed_start_wildcards` docstring in `wildcards.py` gives the test.
  A shell, `source`, or any other program that runs a command line handed to it prompts (`SHELLS` in `wrappers.py`); a shell script run through `bash`/`sh`, and a script string given to a shell's `-c`, are BLOCKed (see Enforcement).
  A `case` statement prompts, since its arms run commands the hook doesn't read (the comment on `SHELL_STRUCTURE_ONLY` in `shell.py`).
  A bash reserved word (`SHELL_RESERVED_WORDS` in `shell.py`) trusted by name in config or settings prompts, since it would approve whatever follows it.
  `wt` (Windows Terminal) always prompts, since the command line it runs in a new tab goes unchecked.
  A batch file (`.cmd`/`.bat`) prompts, since `&` chains, `%`-expansion and `call` hide what it runs; one directly in a `.tmp` folder is BLOCKed instead (see Enforcement).
  This holds in a `trusted_script_dirs` folder too.
  A trusted name counts when written bare (`git`) or as a full path into a folder only an administrator can write (the comment above `ADMIN_ONLY_PROGRAM_TREES` in `paths.py` lists the folders and why each qualifies).
  A program in a trusted location with no extension, or `.exe`, is approved whatever its name, except that a name with a checker or rule of its own is judged by that (the `is_trusted_location_program` docstring in `paths.py` says which paths count).
  Any other program path prompts, because a file there could be named anything.
  A script file (`.py`, `.js`, and the other `CONTENT_CHECKED_SUFFIXES` in `approve.py`) skips these folder rules and goes to the script checker instead.
  A writable folder already on PATH is an accepted risk (the `sets_path` docstring in `approve.py` gives the reason).
- **`python`, `py`, `node`** - approved only when the hook has checked the code that runs, or the call runs none; anything that could change which code loads prompts.
  A plain brace list in a `python` or `node` script's arguments (`det.py page{1,2,3}.json`) is expanded as bash does, and the script is judged on the words it receives; any other brace still prompts (the `_expand_script_args` docstring in `scripts.py` lists the cases).
  `python -m` on a module in `_MODULE_COMMANDS` (`scripts.py`) is checked for a working directory that would load something else in its place, then judged as its command run directly (the `_module_command_ok` docstring).
  `python -m venv` is approved when every folder it names is one a command may write to and is new, empty, or a virtual environment in a folder whose scripts run unread; `--clear`, which empties the folder first, prompts (the `_venv_writes_only_allowed` docstring).
  A script that runs unread from a trusted script folder is approved with an unquoted `*` or `?` in its arguments, since its arguments don't decide its approval; a wildcard in or before the script path is left to [the wildcard rule](#trusted-locations) and the plugin-cache rule below (the `_without_wildcard_args` docstring in `scripts.py`).
  When a command would otherwise prompt, the hook BLOCKs it with a request to quote the URL if one of its script calls starts with the interpreter or script and has an unquoted wildcard in a URL (`find_unquoted_url_block` in `approve.py`).
  A plugin-cache script path with a `*`, spelled from `~` or the home folder, that matches no file is BLOCKed with a request to check the path, since the interpreter could not open it either.
  A `node` test report destination outside the places a command may write is BLOCKed (`detect_node_report_outside` in `enforce.py`).
  The `scripts.py` docstrings (`classify_interpreter_call`, `_check_segment`, `_pin_plugin_cache_glob`) give the full case list.
- **`npx` and `yarn dlx`** - each downloads the package named and runs it, so the one package approved is Prettier, in limited forms on files in a [trusted location](#trusted-locations) (the `is_runner_package_safe` docstring in `commands.py` and the `_npx_ok` docstring in `program_forms.py`).
- **`git apply`** - a report option (`--check`, `--stat`, `--numstat`, `--summary`) is approved anywhere unless the same command turns the report off (`--apply`, `--no-check`, `--no-stat`, `--no-numstat`, `--no-summary`), which prompts.
  A plain `git apply <patch>` is approved inside a git work tree, where a patch reverses with `-R` and git refuses one whose context doesn't match.
  `--unsafe-paths` always prompts, and `--build-fake-ancestor` prompts when its path is outside the places a command may write (the `why` text in `specs/git.json` gives the reason for each flag).
- **`glab ci` pipeline and job reads** - the `glab ci` subcommands in `READ_ONLY_FOR_UNSEEN_ARGS` (`trace`, `get`, `list`, `status`) are approved with any words after them, under `xargs` and `find -exec` as well, since each only reads a pipeline or a job log.
  The rest of `glab ci` prompts; the comment above `READ_ONLY_FOR_UNSEEN_ARGS` in `approve.py` gives the reason for each.
- **`gh` and `glab` help** - `<group> <sub>... --help` is approved for a built-in command group; the comment above `HELP_GROUPS` in `approve.py` gives the reason and the groups.
- **`gh api` and `glab api` writes** - a write is approved when the first rule that matches it in its host's table allows it: `GH_API_WRITES` or `GLAB_API_WRITES` in `commands.py`, where each rule says why in its `why` and the `ApiRule` docstring defines the keys.
  Any other write prompts, apart from the BLOCK redirects and the calls that run because you asked for them in the current turn ([Calls you ask for](#calls-you-ask-for) says which).
  A `glab api` DELETE you didn't ask for always prompts (the comment above `GLAB_API_WRITES` gives the reason).
  A `gh api` DELETE under branches, labels, milestones, `git/refs` or teams prompts; the comment above `GH_API_WRITES` gives the reason.
  A DELETE under pulls, issues, comments or projects is approved where no comment or review rule above it matches, since adding back undoes it (its rule in `GH_API_WRITES`).
- **API branch moves and merges** - `gh api` moving or renaming a branch, merging a pull request or updating its branch from the base, and `glab api` merging a merge request, run when you asked for them ([Calls you ask for](#calls-you-ask-for)), and prompt otherwise.
  Moving or renaming a branch needs your own words to name the branch, its new name, and the repo when the call names one.
  The commit a branch moves to must come from your message or an earlier command's output, and a forced move always prompts.
  Creating a branch is approved, and so is creating a tag with `gh api`, since neither changes an existing branch.
- **`gh api` comments and reviews** - a write to a comment or review endpoint is not approved as reversible, though the path sits under a reversible one (the `allow=False` rules in `GH_API_WRITES`); reading them, and an emoji reaction, stay approved.
  A DELETE of one review (`pulls/<n>/reviews/<n>`) with no flag beyond the method and output filters is approved; its rule in `GH_API_WRITES` gives the reason.
  A top-level comment (`issues/<n>/comments`) is BLOCKed with a redirect to `gh pr comment` or `gh issue comment` (an entry in `blocks.json`).
- **`glab` merge request and issue comments** - `glab mr note create` and `glab issue note` with an `-m` message run when you asked for them ([Calls you ask for](#calls-you-ask-for)), and prompt otherwise.
  A `glab api` write to a merge request's notes or discussions, or an issue's notes, is BLOCKed with a redirect to those commands (an entry in `blocks.json`).
  So is the bare `glab mr note <id> -m "text"`, which glab runs as `create`, with a redirect to `glab mr note create` (an entry in `blocks.json`).
- **`glab ci retry`** - re-running a job runs whatever the job does, which its name can't show.
  It runs when you asked for it ([Calls you ask for](#calls-you-ask-for)): the call names the job, your current-turn words name the job and any `-R` repo, and the pipeline id (`-p`) need not appear.
  It prompts otherwise.
- **`glab` merges** - `glab mr merge` and its alias `glab mr accept` are approved with any flags (the `is_glab_command_safe` docstring in `commands.py` gives the reason).
- **`glab api` endpoint with an unquoted `?`** - `glab api groups/g/members/all?user_ids=0` is approved like the quoted form, as `gh api` does.
  Bash could swap the `?` for a local file's name, but that only names another endpoint, which the same method check judges.
  Any other unquoted wildcard, or a `?` outside the endpoint word, prompts (`_glab_endpoint_question_mark` in `commands.py`).
- **`glab` subcommands judged by flag** - a subcommand in `GLAB_COMMANDS` in `commands.py` is approved in the forms its entry allows, where its `why` says how the call is undone, the comment above its flag sets says why each unlisted flag prompts, and the `GlabCommand` docstring defines the keys.
  A `glab api` POST that opens a merge request or an issue is approved when its fields are among the ones its `glab mr create` or `glab issue create` flags send (the comment above `_GLAB_NEW_ITEM_FIELDS` in `commands.py`); any other field prompts.
  A `glab mr update` description taken from `-` (`-d -`, `--description -`, `--description-file -`) is BLOCKed with a redirect to `--description-file` on a `.tmp` file (an entry in `blocks.json`).
  A `glab api` PUT or PATCH to one merge request is BLOCKed with a redirect to `glab mr update` (an entry in `blocks.json`).
- **`glab` draft review comments** - `glab mr note draft create`, `list`, `update` and `delete` are approved (`delete` also takes `--yes` or `-y`, which only skips glab's confirmation), since a pending comment is visible only to its author until `publish`, which prompts, as does `--attach`.
  The body comes from `-m` or piped stdin; an inline `-m` body with a line starting `/` (a GitLab quick action run on publish) prompts.
  A `glab api` write to a merge request's `draft_notes` is BLOCKed with a redirect to that command (an entry in `blocks.json`).
- **`glab api` write parameters** - a parameter is read as the `_glab_params` docstring in `commands.py` states, from the query string and `-f`/`-F` fields alike, and a `GLAB_API_WRITES` rule that takes any field passes each one as `_glab_any_param_ok` allows.
- **Cloud and database tools** - `gcloud`, `bq`, `gsutil`, `az`, `aws`, `docker`,
  `docker-compose`, `kubectl`, `terraform`, and `tofu` are approved only as the [`cloud.py` docstring](safe_compounds/cloud.py) states, and every `psql` call prompts.
- **Enforcement (BLOCK → rewrite)** - heredocs, output/input redirection, inline
  `python -c` / `node -e` / a shell's `-c`, alone or bundled with other flags, run directly or through a wrapper (the `detect_inline_script` docstring), `python` / `py` / `node` reading code from stdin (`-`, or no script at all), PowerShell cmdlets in bash, `cmd /c` in any spelling, run directly or through a wrapper the hook reads (the `detect_cmd_c` docstring), `sed -i`, `$VAR`
  expansion, `VAR=...` assignment, a `cd`/`pushd`/`popd` to another folder with more commands after it, a redundant `cd` to the working directory (`cd . ;`, redirections after the target included) opening a command, and complex bash (loops, `$()`, conditionals,
  3+-stage pipelines, brace groups; a loop or conditional keyword inside quotes or escaped by a backslash is not counted, with exceptions in the `detect_complex_bash` docstring), and shell scripts run directly or via
  `bash`/`sh`, or a batch file (`.cmd`/`.bat`) directly in a `.tmp` folder
  (rewrite as a `.tmp/` Python script).
  Also BLOCKed: `xargs` or `find -exec` choosing the script Python or node runs, with a request to name each script (the `detect_wrapper_picks_script` docstring); `pwsh`/`powershell` from Bash, apart from reading one environment variable (the `is_powershell_safe` docstring); an unbounded `find` from `/`, a drive root, or home, or from a wildcard path that takes everything in one of them or can match one of them or a folder above home (the `_is_wide_find_root` docstring in `enforce.py`); a command naming a saved tool result or chat attachment under `~/.claude`; and the forms of a program with a spec that the spec blocks, such as a force `git push`, `git worktree remove --force` and `git gh` (`"on_use": "block"` entries in `specs/git.json`).
  So is a `cp` or `mv` into a temp-named folder directly under home (`~/sc-tmp`, `~/tmp`), with a request to use `.tmp/` (the `detect_home_temp_folder_copy` docstring).
  So is an HTML escape (`&amp;`, `&lt;`, `&gt;`) outside quotes and comments (the `detect_html_escape` docstring in `enforce.py`).
  So is a cloud, container, infrastructure, or database CLI run through its batch file (`gcloud.cmd`, or a full path ending in `az.bat`; a relative path is the project's own script and is left alone), with a request to run the bare name, which the tool's rules then judge (the `detect_cloud_batch_spelling` docstring).
  So is `tofu` or `terraform` run by a path into a folder that is neither a trusted location nor admin-only, with a request for the bare name (the `detect_tofu_by_path` docstring).
  So is `tofu show -json` (or `terraform`), since the JSON prints sensitive values in plaintext into the session and a prompt asks Russell to judge a plan he can't read for secrets; the message names `tools/tofu_plan_view.py`, which prints the same plan with every value the plan marks sensitive replaced (entries in `blocks.json`; `tofu state show -json` is covered too).
  So is `tofu plan` (or `terraform`) with `-state-out` or `-backup`, with a request to re-run it without them (an entry in `blocks.json`).
  So is `tofu test` (or `terraform test`) beside a command that could change the test files it loads, with a request to run the two in separate calls; the test is then approved when every `run` block plans (the `find_test_beside_change_block` docstring in `approve.py`).
  So is `gh pr create` run through `env -C`, with a request to run it from the working directory with `--head` (the `detect_env_chdir_pr_create` docstring).
  So is `git checkout --ours` or `--theirs` for the whole tree (`-- .`), with or without `-C`, with a request to name each conflicted file (the `detect_checkout_stage_whole_tree` docstring).
  So is a `claude` call that starts a session (`-p` or `--bg`) or grants a session tool permissions, with a pointer to a session-mgr handoff (an entry in `blocks.json`).
  So is `claude agents` without `--json`, which opens the interactive agent view (an entry in `blocks.json`).
  So is `python -m py_spy`, which fails because the py-spy package has no Python module, with a request to run the `py-spy` program (the `detect_py_spy_module` docstring).
  So is a program run by its full path when the bare name, looked up on PATH, runs that same file, with a request to use the bare name (the `detect_full_path_program` docstring).
  So is `$<digit>` outside single quotes, a bare `$0` aside, in a command with no `set --`, and `$[` outside single quotes, which bash reads as arithmetic (the `detect_positional_expansion` docstring).
  So is a command the hook would otherwise approve that starts jobs with `&` and then `wait`s for them, with a request to use the Bash tool's `run_in_background` instead (the comment above `BACKGROUND_JOB_REASON` in `hook.py`).
  So is a command headed for a prompt that bash can't parse, with bash's own error in the message (the `detect_syntax_error` docstring).
  Each returns a message pointing at the validatable alternative.
- **Nonexistent flags (BLOCK)** - a call headed for a prompt that passes a flag its program doesn't have is blocked with the flag's name, since it would fail however you answered.
  The [`unknown_flags.py` docstring](safe_compounds/unknown_flags.py) lists the programs it can ask and how.
- **Write/Edit** - approves files in a [trusted location](#trusted-locations) and in `.claude/{skills,commands,screenshots}`, plus the hook's own `~/.claude/safe-compounds-config.json`, with the exceptions that section lists.
  The config file is approved by that exact path, so a session can edit the hook's trusted folders and approval settings without a hook prompt.
  Claude Code may still confirm that write itself.
  A new file directly in a Claude project folder (`~/.claude/projects/<project>/`) is BLOCKed with a redirect to `.tmp/`, from Write/Edit and from the shell writers alike (the `is_new_loose_project_file` docstring in `paths.py`, and `_written_paths` in `enforce.py`).
  A write into a saved tool result folder or `~/.claude/uploads/` is BLOCKed with a redirect to `.tmp/`, since Claude Code confirms it whatever the hook decides (`SAVED_FILE_PATTERN` in `paths.py`).
  The path is judged with `..` resolved, so `.tmp/../x` is judged where it lands; the redirection-target check (`is_output_redirection_safe` in `commands.py`) does the same.
  A trusted destination folder takes new files only (the reason: the trusted-destination check in `writes.py`).
  A new file or folder directly in home or a drive root is BLOCKed, as [Trusted locations](#trusted-locations) says.
- **MCP** - approves read-only and reversible-write verbs; prompts on destructive
  verbs (`delete`, `purge`, …).
  Known read-only or surely reversible tools whose names carry no verb from the
  lists in `mcp.py` are built in and approved by full name.
  A tool in `MCP_INPUT_RULES` in `mcp.py` is judged by its input: accepting a
  calendar invite with no comment is approved, and every other reply prompts.
  The Claude in Chrome `computer` tool is approved for the actions that only look (the `_is_chrome_look` docstring in `mcp.py`).
  Whole servers can be blanket-approved via config, and individual tools (by full
  name) can be blanket-approved too.
- **Workflow** - approves a saved workflow named in `workflow_blanket_names`; an inline script is approved by the AI when it reads the prompts the script hands to `agent()` as safe, and prompts otherwise.
- **TaskStop** - approved when its only input is a `task_id` (the `hook.py` docstring gives the reason); any other input prompts.
- **EnterWorktree / ExitWorktree** - approves creating a new worktree and leaving one without forcing past unsaved work; entering an existing worktree or forcing a discard is BLOCKed with a redirect (the `worktree_tool.py` docstring gives the reasons).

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

A script in a trusted location or a `trusted_script_dirs` folder runs without the AI check of its contents.
Built in, those folders are every [trusted location](#trusted-locations), tracked and untracked files alike, and `~/.claude/` or `CLAUDE_CONFIG_DIR` (installed plugins).
`pytest` (or `python -m pytest`) and `node --test` on test files and folders in those places also run without the AI check; both pytest forms also need their working directory in one of them.
`go test` and `go vet` on a repo's own code also run without the AI check, in the forms the `go_tests.py` docstring allows.
Any other script gets the check, and so does a script path that still holds a shell variable the hook can't resolve.

A `trusted_script_dirs` entry adds one folder, named by its absolute path; a relative entry adds nothing, since a folder inside a repo is already trusted.

| Key | Purpose |
|-----|---------|
| `trusted_commands` | Private commands, trusted on this machine and never synced to the shared PR (a program with a rule stays under that rule, per "What it does") |
| `curl_domains` | Bare domain names (`example.com`) that curl may reach with any method, subdomains included |
| `mcp_blanket_servers` | MCP servers whose every tool is approved |
| `mcp_blanket_tools` | Individual MCP tools, by full name, that are approved |
| `trusted_script_dirs` | Extra folders whose Python and JavaScript scripts run without the AI check of their contents |
| `trusted_destination_dirs` | Extra folders outside the repo, beyond the built-in `~/Downloads`, that `cp`/`mv`/`ln`/`mkdir` and `unzip -n` may write to and Write/Edit may create new files in |
| `recoverable_delete_dirs` | Folders where a deleted file can be brought back, which widen where `rm` is approved ([Trusted locations](#trusted-locations)); name each by its absolute or `~` path |
| `learned_sync_exclude` | Program and subcommand names never proposed in the shared PR |
| `workflow_blanket_names` | Saved workflow names (`tool_input.name`) to approve |
| `auto_explain_repo` | Your local checkout of this repo; turns on an investigation for deferred calls that prompt ([Investigating prompts](#investigating-prompts) says which) |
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
- `SAFE_COMPOUNDS_NO_FLAG_LOOKUP=1` - ask no program whether a flag exists (used by the test suite).

The AI fallback uses `ANTHROPIC_HOOK_API_KEY` / `ANTHROPIC_API_KEY`, or Vertex
via `ANTHROPIC_VERTEX_PROJECT_ID`. With no credentials, AI calls return
"undecided" and the command falls through to a prompt.

## Proposed rules

When no rule covers a command - a program the hook doesn't recognize, run from outside a [trusted location](#trusted-locations), or a new subcommand of `npm`, `yarn`, `pip`, `pnpm`, `bun`, or `gh` - the AI judges that one call, and its verdict decides only that call (the `judge_command` docstring in `commands.py` says why).
The judge applies [Philosophy](#philosophy), and the hook appends the command, the verdict, and the judge's one-line reason to `~/.claude/safe-compounds-journal.jsonl`, a machine-local journal it never reads back.

`tools/sync_learned.py` turns the journal into proposed rules in one rolling PR from the `safe-compounds-learned` branch.
You decide every rule by reviewing that PR: edit the branch to drop one, and merge to accept the rest.
The script's docstring gives its steps, and what it does when a run fails.
As soon as the AI judges a command safe, the hook starts the script in the background through the `session-mgr` plugin.
Run **`/safe-compounds:sync-learned`** to propose rules on demand.

A rule takes the widest scope that keeps every form it approves read-only or surely reversible; [Rule or code](#rule-or-code) says where a proposed rule lands.

A name in your `trusted_commands` or `learned_sync_exclude` config is never proposed, as a program or a subcommand, so internal tool names stay out of the public repo.
The `curl` judge remembers its verdicts on this machine instead, per exact endpoint, as the `curl_judge.py` docstring explains.

## Calls you ask for

An irreversible call you asked for in the current turn runs without a prompt.
The global `CLAUDE.md` rule that a final act waits for you "unless he says to do it in that moment" is the standard, and the hook reads that moment from the session transcript just before the prompt would appear.

A shape listed in `safe_compounds/transcript_approvable.json` is checked just before its prompt, with a script that finds each target the entry names in the conversation.
A shape joins the list by a data entry, which an investigation proposes with the `transcript-rule` verdict ([Investigating prompts](#investigating-prompts)).
Any other call takes the general path when `transcript_approval_general` in your [config](#configuration) is `on`.
The general path takes only calls that talk to a server and print, so the call's own words say all it does: `gh api`, `glab api`, and `curl` in a narrow shape.
Every other call keeps its prompt, since a program that runs code, writes files, or drives a screen can do more than its words say.
Just before its prompt, the hook checks that the call is outside the kinds this path never approves (credentials, granting access, money, a push, commit or merge made straight to a branch, messages to people), and that every opaque id in it appeared earlier in the session.
Then the AI checks that your own words this turn name the action and what it acts on.
With `shadow`, the general path records each call it would approve and still prompts; `jq -c 'select(.verdict=="would-approve")' ~/.claude/safe-compounds-transcript-approvals.jsonl` lists them.
On either path only your current-turn words authorize the call, and each approval runs once.
The [`transcript_approval.py` docstring](safe_compounds/transcript_approval.py) gives the entry format, which messages count, the general path's steps, and every check.

Each approval is recorded in `~/.claude/safe-compounds-transcript-approvals.jsonl`, which is how the check knows a turn's approval was already used.
`tools/judge_eval.py --judge transcript` measures both paths' AI step against labeled cases.

## Investigating prompts

With `auto_explain_repo` set in your config, a call the hook defers that goes on to prompt you is investigated automatically, apart from the cases below.
The hook records the call with why it deferred, and when Claude Code is about to show the prompt (its `PermissionRequest` event), starts `tools/explain.py` on it in the background, which starts a Sonnet session for the call through the session-mgr plugin; the `prompts.py` and `explain.py` docstrings give the steps.
That session follows [`investigate-prompt.md`](investigate-prompt.md).
A deferred call that a settings allow rule or Claude Code's own checks let through never prompts, so it gets no investigation.
Neither does a call from an investigation session, whose probe commands would otherwise start investigations of their own.
Nor does a repeat you already settled as stays-a-prompt: when you settle that verdict, the session proposes a pattern for the calls its reason covers, and a later call the pattern matches is recorded in the ledger as `settled-repeat` in place of a launch (the `settled_cover` docstring in `explain.py` says when).
When main, or a rule you chose whose PR is still open, already handles the call, it records that and closes without bringing you anything.
It closes on a repeat of a shape you settled as stays-a-prompt, when that verdict's reason still covers the call's input, first asking you to agree to a covers pattern that matches the call.
Otherwise it judges the call's command shape against [Philosophy](#philosophy), brings you its result and recommendation, and records the verdict you settle on in a ledger on this machine.
When you pick a rule (allow, block, or approvable on your word), it opens a draft PR for that rule and stays open until you ship or drop it.
Any other repeat of a shape gets an investigation too, and the repeat's brief lists that shape's earlier verdicts.
The brief also carries the call's full command text in a code block, and the session's first reply quotes it to Russell before any analysis ([`investigate-prompt.md`](investigate-prompt.md) gives the format).
Each launch names its shape to session-mgr as the work it is for, so a repeat that arrives while an investigation of its shape is still running is handed to that session as a note; the `explain.py launch` docstring says how, and what happens when the note can't be delivered.
The `shape_key` docstring says what a shape holds.
For a prompt that never passed through the hook's deferral, ask a session to follow `investigate-prompt.md` on that call.

## Adding a safe command

When a command prompted and you believe it is safe, check it against [Philosophy](#philosophy) first, including its standard for cloud and database CLIs.
One that passes goes where its form belongs:

| Case | Where to add |
|------|-------------|
| New tool that is read-only or surely reversible in every form, whatever its arguments | `TRUSTED_COMMANDS` in `trust.py` |
| A command, or a command and subcommand, that reads in every form whatever words follow, so `xargs` may append arguments to it | `READ_ONLY_FOR_UNSEEN_ARGS` in `approve.py` |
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

For a change to the source, add a corpus case in `tests/corpus_def.py` for the new decision, run the tests, and open a PR.

### Rule or code

A program safe in only some forms gets a `tool_rules.json` rule when one approves no form beyond its safe ones; a rule that approves fewer forms than are safe is fine.
Two differences between the homes settle most cases:

- **Where a refusal goes.**
  A form a `tool_rules.json` rule doesn't pass goes to the AI judge (`is_unknown_command_safe` in `commands.py`), and a form a `program_forms.py` rule refuses prompts.
  A program's rule goes in code when a form it refuses runs another program, deletes, writes a file outside the folders the rule allows, or changes system or account settings, so that form always prompts.
  A write outside those folders sends a rule to code because writing to a shell startup or config file changes settings.
  Where the AI already judges a program for want of a rule ([Proposed rules](#proposed-rules)), a `tool_rules.json` rule only approves some forms without a call; the proposed rules land there for that reason.
- **What the `tool_rules.json` keys can read.**
  Its keys read a subcommand in first place, a flag by name, and every path argument.
  A program's rule goes in code when its safe forms turn on more than that: the shape of a positional argument, an option's value, a program text to parse, or a live process lookup.

## Architecture

```
hook.py                  entrypoint / orchestrator (decision order)
safe_compounds/
  shell.py               tokenizing, segment splitting, command-name extraction
  paths.py               cross-platform "is this path inside an allowed area?"
  trust.py               the trusted command set (base + config + settings)
  config.py              consumer config (domains, servers, commands, dirs)
  ai.py                  single Claude Haiku request impl (fallback classifier)
  standard.py            the Philosophy as the command and script judges state it
  learned.py             machine-local store of the curl judge's endpoints
  journal.py             machine-local journal of AI verdicts, read by the rule proposer
  prompts.py             records each deferred call and starts its investigation when it prompts
  transcript_approval.py approves an eligible call you asked for in the current turn
  transcript_approvable.json  the shapes it may approve
  session_mgr.py         finds session-mgr's scripts for background work
  rules.py               per-program rules from tool_rules.json
  scripts.py             node/python script safety analysis (deny-by-default)
  engine.py              the shape engine: judges a program by its spec in specs/
  specs/                 one JSON spec per program the engine judges (git)
  checks.py              the live-state checks a spec entry names
  tofu_tests.py          reads the test files a `tofu test` would load
  commands.py            subcommand table (gh/npm/yarn/pip/pnpm/bun via a
                         spec table) + bespoke checkers (curl/sed/start/explorer/file ops/taskkill)
  cloud.py               specs for cloud/container/infrastructure/database CLIs,
                         whose subcommands run several words deep
  wrappers.py            finds the commands env/timeout/xargs/find -exec/... run
  wildcards.py           writes out wildcards that match only trusted-location files; quotes `find`'s fixed-start ones
  unknown_flags.py       asks a program whether a flag exists, and blocks one it lacks
  procs.py               live Windows process-ancestry walk (ctypes, no deps) -
                         backs the taskkill checker's tab-host and own-descendant proofs
                         and the kill rule's own-descendant proof,
                         and treats a PID already gone from the process table as safe
  process_prompt.py      names what a refused taskkill would stop, for its prompt
  archives.py            unzip/tar/zip checkers: which options and destinations pass
  program_forms.py       rules in code for programs safe in only some forms
  enforce.py             the BLOCK rules ("rewrite into a validatable form") that need code
  blocks.json            the BLOCK rules that are a program, subcommand words, a flag or an API endpoint
  blocks.py              reads blocks.json
  approve.py             per-segment trust decision
  go_tests.py            go test/vet checker: which folders, options, and packages pass
  mcp.py                 MCP tool classification
  writes.py              Write/Edit handling
  curl_judge.py          AI judgment of a write-flagged curl to an untrusted host
  workflow.py            Workflow tool classification
  worktree_tool.py       EnterWorktree / ExitWorktree classification
commands/sync-learned.md slash command to propose rules on demand
tools/sync_learned.py    rule proposer (after a SAFE verdict + on demand): journal -> commits in a rolling PR
tools/judge_eval.py      measures the command judge, or the transcript check, against labeled cases, with real AI calls
tools/spec_skeleton.py   generates a spec's skeleton from a program's help output
tools/explain.py         gives a call that prompted its investigation, or records it as a settled repeat; its ledger and trace
investigate-prompt.md    what an investigation session does
```

Each module's docstrings and comments hold the full rules for what it decides and why; read them before changing that module.

A program with a spec file is judged by `engine.py` ([Programs with a spec](#programs-with-a-spec)).
The other subcommand-shaped tools (gh, the package managers, the cloud and database
CLIs) share one `check_subcommand_tool` engine driven by `SUBCOMMAND_SPECS` in
`commands.py` - adding a new such tool is a table entry (in `CLOUD_SPECS` in
`cloud.py` for a cloud or database CLI), not new code.
Tools whose safety isn't
subcommand-shaped (curl URLs, `sed -i`, `start`/`explorer` targets,
working-directory and trusted-location file ops, `unzip`/`tar`/`zip` (see `archives.py` above),
`taskkill` (see `procs.py` above), `go test`/`go vet` (see `go_tests.py` above), and the programs whose rule lives in code
(see `program_forms.py` above)) stay
as small purpose-built checkers.

One orchestrator (not two separate hook processes) preserves the block-then-
approve ordering, which the Write/Edit path depends on (a temp-named file
*inside* `.tmp/` must be allowed, not redirected).

## Tests (run locally as needed)

```
python -m pip install pytest
python -m pytest plugins/safe-compounds
```

`tests/corpus_def.py` is the behavior spec: each case carries the decision the
hook must produce (`expect`). `test_characterization.py` runs the hook as a
subprocess (exactly how the harness invokes it) over the corpus and asserts each
decision; `test_units.py` covers the parsing/classification helpers. Everything
is hermetic - the autouse fixture in `tests/conftest.py` keeps every test off
this machine's `~/.claude` files and the AI, with the trusted set pinned (generated from `trust.py` at
test time, so it can't drift), config from a fixture, temp working dirs. There's
no CI; run these locally when you change the hook.

## Requirements

- Python 3 on `PATH` (the harness runs `python "${CLAUDE_PLUGIN_ROOT}/hook.py"`).
- The `session-mgr` plugin, to start the [investigation sessions](#investigating-prompts) and the [rule proposer](#proposed-rules).
