# safe-compounds: judge commands by shape, starting with git

## Goal

Every program safe in only some forms is judged by a small set of shared shapes, and judging a new command, option, or config key is a data edit in that program's spec file.
A behavior that more than one command or subcommand needs is written once, in the engine that reads the shapes.
A command spelled in a form the shapes don't read, when an equivalent spelling exists that they do, is BLOCKed with that spelling.
Each behavior has one home: the spec entry that sets it, or the docstring of the one check that implements it.

## What the code holds today

Most additions are data edits already: a subcommand, a flag that makes it unsafe, or a program safe in some forms each go in a table, per the README's "Adding a safe command".
Six formats exist, each with its own argument reading:

- **`tool_rules.json` rules in `rules.py`:** `subcommands`, `unless_flags`, `paths_inside_repo`, with its own flag matcher.
- **`SUBCOMMAND_SPECS` table in `commands.py`:** `trusted`, `conditional`, and four slots (`specials`, `segment_specials`, `segment_check`, `output_check`) that point at functions.
- **Cloud nested specs in `cloud.py`:** closed `value_flags` and `bare_flags` and a `guard` function, with its own `_flag_span`.
- **`WRITER_SPECS` table in `program_forms.py`:** `valued`, `outputs`, `refuse`, `positional_outputs`.
- **Per-program checkers in `program_forms.py`:** pandoc, decktape, yt-dlp, snyk, trivy, grype and claude each restate the same three sets (options that take a value, options that run a program, options that write a file) as module constants plus a function.
- **Git's functions behind the `SUBCOMMAND_SPECS` slots (`GIT_SPEC`):** about 380 lines of force-push and delete detection, output paths, new-repo targets, `-c` keys, and program-naming options, each parsing arguments its own way.

No shape can say that an option's value is a program, or that a config key is safe to set, so #1743 and #1747 wrote those as functions.
Abbreviated long options and clustered short options are read in five places, each slightly differently (`rules._has_flag`, `cloud._flag_span`, `commands._names_option`, `commands._git_output_paths`, `shell.split_options`), which leaves two false prompts: a push option's value containing `d` reads as a delete, and a clone short option's value containing `u` or `c` reads as a program option.

## Gaps reproduced on 2026-12-05

Each of these was reproduced on current main with `tools/explain.py trace` against a throwaway local repo.
The repo is public, so the exact command lines stay in a local `.tmp/` file, and the cases below are named by kind.

- **G1: some subcommands run programs unchecked.**
  Three git subcommands have an option or mode that runs a program, and none is checked.
- **G2: a saved setting changes later calls.**
  A persisted setting can change what a later approved call does.
- **G3: one config route goes unchecked.**
  One way of setting config for a single call goes unchecked on most subcommands.
- **G4: the checker and bash read expansions differently.**
  Some bash expansions are read differently by the checker than by bash.
- **G5: a compound command's live check goes stale.**
  A live check in a compound command reads state that an earlier segment of the same command changes.
- **G6: a wrapped command is judged on rebuilt text.**
  Reproduced only toward extra prompts: a quoted word under `timeout` is judged as if unquoted, and prompts where the same call alone is approved.
- **G7: a live check reads the wrong place.**
  One live check reads state from somewhere other than where the command acts.

## Design

The design below follows the Decisions at the end.

### One spec format, three shapes

Each program safe in only some forms gets `safe_compounds/specs/<program>.json`, in one format that covers what the six formats above express between them.
A spec gives each risky option or positional a **role** from a closed vocabulary.
JSON keeps the specs writable by `tools/sync_learned.py`, and each entry's `why` field holds what a code comment would.

A program takes one of three shapes:

- **A spec with a subcommand tree:** `subcommands`, nested to any depth, each with its own options and positionals.
  Git, the package managers, the cloud CLIs, snyk, trivy and claude take this shape, as does a `tool_rules.json` program whose rule lists subcommands.
- **A spec with options and operands:** top-level `options` and `positionals` with no subcommands.
  The other `tool_rules.json` programs, the `WRITER_SPECS` programs, pandoc, decktape, yt-dlp and grype take this shape.
- **A program safe in every form:** a name in `TRUSTED_COMMANDS`, with no spec file.

Checks that judge something other than a command's words keep their own modules: curl's hosts, the content of Python and JavaScript scripts, gh and glab with their API bodies, `start` and `explorer` targets, and MCP and Write/Edit calls.

A spec entry's shape, shown with a push option #1747 already refuses:

```json
{
  "program": "git",
  "fallback": "prompt",
  "global_options": {
    "-C": {"value": "required", "role": "chdir"},
    "-c": {"value": "required", "role": "sets_config"}
  },
  "subcommands": {
    "push": {
      "options": {
        "--receive-pack": {"value": "required", "role": "runs_program",
                           "why": "names the program git runs on the remote end"},
        "-o --push-option": {"value": "required"},
        "-d --delete": {"role": "deletes", "check": "remote_branch_held"}
      },
      "positionals": [{"name": "remote"}, {"name": "refspec", "repeat": true}]
    }
  },
  "config_keys": {"settable": {"user.name": "*", "core.pager": ["cat", "less", ""]}}
}
```

Option groups that several subcommands share live once in a top-level `option_sets` map, and a subcommand lists the sets it takes, so a role given on a shared option holds for every subcommand that takes it.
Git's diff, revision-walk, decoration and fetch options are sets.

### Normalize or block

Each program has one standard spelling the shapes read, and the engine BLOCKs any other spelling of a form that has one, with a message giving the standard spelling.
The message is built from the spec, so it names the full option or the rewritten command.
For git that means:

- **Abbreviated long options block.**
  A prefix of exactly one listed long option (`--recei` for `--receive-pack`) blocks with the full name.
  A prefix of two or more listed options is ambiguous to git as well, so it goes to the fallback.
- **A `:branch` refspec delete blocks.**
  It blocks with the `--delete <branch>` spelling, which the delete role reads.
- **Words bash would rewrite block.**
  A brace group with a comma or `..`, or an unquoted wildcard, anywhere among a spec program's words blocks with a request to write the words out or quote the pattern (closes G4).
  Bash expands a wildcard into file names the roles never see, and a file named `+main` turns `git push origin *` into a force push.
- **A live-checked call runs alone.**
  A call whose approval reads live state, inside a compound command or a wrapper, blocks with a request to run it as its own command (closes G5).
- **`git apply` reads as a normal subcommand.**
  Its whole-command pattern goes; `apply` takes listed options like any subcommand.

A form keeps code only when no spelling makes its safety visible in the words: a live lookup, or a program text to parse.

### The engine applies every shared concept

One engine reads any spec, so these hold for every program with no per-program code:

- **Judge the words bash hands over.**
  The engine judges the words bash hands the program (`shell.bash_words`).
  A wrapper hands the engine the words of the command it runs (`wrappers.unwrap`), so a spec program under `timeout`, `env` or `xargs` gets the same decision it gets alone (closes G6).
  `wrappers.join` stays for the programs without a spec until phase 3 moves the last of them.
- **One parser reads every option.**
  It reads clustered short options, a value attached to a short option, `--name=value`, and `--name value`, and everything after `--` is positional.
  An option the spec gives a value consumes the next word as that value, which closes the two false prompts.
  A separate value that itself starts with `-` is also read as options in its place, and each listed option that reading finds is judged too, so a value kind the spec gets wrong can't hide a risky option.
  Those options can only refuse a call: `requires_any` counts the options the call carries as written.
- **A subcommand can name its default.**
  `default_subcommand` names the nested subcommand a call naming none runs, as git runs `stash push` for `git stash -m x` and `reflog show` for `git reflog HEAD`.
  Any other unlisted word where a nested subcommand goes falls back.
- **Unlisted options go to the fallback.**
  An option the spec doesn't list goes to the spec's `fallback`.
- **Every risky option gets a role.**
  Each role has one engine behavior, and an option or positional that runs a program carries `runs_program`, which closes G1:

  | Role | Engine behavior |
  |---|---|
  | `runs_program` | prompts |
  | `loads_code` | prompts (the value names a file the program reads as code or configuration) |
  | `prompts` | prompts, for a form that is risky without running code itself (pointing git at another repository's internals, reading config from the environment) |
  | `writes` | the value must be a place a command may write (`_dest_allowed`) |
  | `new_repo` | the folder must be in the working directory or a trusted location |
  | `deletes`, `forces` | prompt, unless the entry names a `check` that passes; `"on_use": "block"` with a `message` blocks instead |
  | `sets_config` | the `key=value` goes to the config-key rule below |
  | `chdir` | later relative paths and live checks are read from this folder |

- **A role can be scoped to some uses.**
  `when` and `match` limit an entry to values matching a pattern (`--exec-path` runs a program only when given a value), `unless_first_positional` lifts a role when the first positional matches (`reset --hard origin/<branch>`), and `forms` lists several such field groups on one entry, each applied on its own.
  A positional's `default` is the value its role judges when the call leaves it out, so `git init` with no folder judges `.`.
- **One rule judges every config key.**
  Every route that sets a config value (`-c`, a clone's `--config`, a write by `git config`) resolves to a key and a value, and the key must be in the spec's `config_keys.settable` allowlist.
  A key's entry is `"*"` for any value, a list of the values it may take, or a role its value carries (`format.outputdirectory` writes).
  `changes_config` marks the `git config` modes that write, so a `git config` read passes without a key check.
  This closes G2 and G3 for every subcommand at once.
- **A subcommand can require an option.**
  `requires_any` on a subcommand lists options of which one must be present, which expresses `clean` (dry run only) and `apply` (a report option only).
- **A value can be held to a pattern.**
  `match` and `refuse_match` on an option or positional hold its value to a pattern, which expresses `reset --hard` to a remote branch, `checkout` refusing `.`, and pandoc's Lua formats.
- **Live checks read where the command acts.**
  A check that reads live state reads it from the working directory moved by each `-C` the call gives (closes G7), and only when that folder is in the working directory or a trusted location, since git runs the programs a repository's own config names while it reads.
  The entry naming the check lists in `with_only` the options the call may carry beside it, so an option that points the call elsewhere (`--git-dir`, `--namespace`) prompts.
- **A block form blocks whatever else the call carries.**
  The engine reads the words a second time past anything unlisted to find an `on_use: block` form, and a segment whose words turn on a substitution or variable is split as written and searched the same way.

### Named checks hold only live state and program text

`safe_compounds/checks.py` holds a registry of functions a spec names in `check`, each taking the parsed call and returning a verdict with its reason.
Git keeps one, `remote_branch_held`.

### Where each call lands

A call lands in one of four places:

- **A spelling the shapes don't read blocks,** with the standard spelling, per "Normalize or block".
- **A role refusal prompts,** or blocks where its entry says so.
- **An unlisted subcommand or option goes to the fallback:** `prompt`, or `ai` for the AI judge of that one call.
- **Everything else is approved.**

The `fallback` field replaces the README's "Rule or code" split, so `tool_rules.json` and the program-form checkers share one home.

### How the docs point at the specs

With each behavior's home set as the Goal says, the rest of the docs point there.
The `why` of the entry that refused a call is the reason the hook logs and an investigation reads.
The README describes the engine, the standard spellings, and the role table once, and points at `specs/` for what each program allows.
`investigate-prompt.md` and the daily lessons prompt point at the spec file of the program in question.

### Adding a command

Each common addition is one data edit:

- **An option that runs a program:** one entry with `"role": "runs_program"` and its `why`.
- **A config key safe to set:** one entry in `config_keys.settable`.
- **A subcommand safe as listed:** one entry under `subcommands` with its options.
- **A program with no spec yet:** one new spec file, its skeleton generated by `tools/spec_skeleton.py` from the program's `-h` output for each subcommand and, where it has them, its HTML manual pages, with a person or session assigning roles.

## Migration

Each phase is one PR that adds the acceptance cases it closes and deletes the code it replaces.

1. **Engine and git.**
   The parser, the roles, the standard-spelling blocks, `checks.py`, `specs/git.json`, and `tools/spec_skeleton.py`.
   `GIT_SPEC` and the git functions in `commands.py` go.
   Closes G1 through G7 and the two false prompts.
2. **Package managers and `tool_rules.json`.**
   npm, yarn, pip, pnpm, bun, schtasks, reg, wevtutil and every `tool_rules.json` entry become spec files, and `tools/sync_learned.py` writes its proposals into them.
3. **Cloud CLIs and program forms.**
   The `cloud.py` specs, `WRITER_SPECS`, and the pandoc, decktape, yt-dlp, snyk, trivy, grype and claude checkers become spec files.
   Each remaining checker either gets a standard spelling and a block, or becomes a named check when its safety turns on live state or program text: rm's repo-sized delete, awk's program text, and kill's process lookup.

### Forms the later phases carry

The forms main gained in #1758 keep their decisions in phase 1, which leaves their code in place.
Held against the three shapes for the later phases:

- **yt-dlp's options and `glab mr update`** fit the option-and-operand and subcommand-tree shapes as they stand.
- **rm's wildcard arguments** turn on which files a wildcard matches on disk, so they become a named check in phase 3.
- **pytest's working folder** turns on the folder the tests run from and the files there, so it stays with the script checks in `scripts.py`.
- **The `python -m` module table** needs a shape the format lacks: a value that selects another program's spec (`python -m yt_dlp` takes yt-dlp's options, `python -m docx2pdf` docx2pdf's).
  Phase 3 adds a `runs_spec` role whose value names the spec that judges the remaining words.
- **The xargs and `find -exec` block covering node** is a wrapper rule in `enforce.py`, outside any program's spec.

## Acceptance cases

Phase 1 ships with these corpus cases:

- **Each reproduced gap gets a case:** G1, G2 and G3 expect a prompt, G4 and G5 a block, G6 the same decision as the unwrapped call, and G7 a live check that reads where the command acts.
- **The two false prompts get approved:** a push option value containing `d` and clone short-option values containing `u` or `c` are approved.
- **Standard-spelling blocks get cases:** an abbreviated long option and a `:branch` delete each expect a block naming the standard spelling.
- **Every other corpus decision holds:** the PR lists each existing case whose decision moves to a block, and every other case passes unchanged.

## Tests across the migration

The corpus in `tests/corpus_def.py`, which `test_characterization.py` runs through `hook.py` as Claude Code does, is the check every phase runs against, alongside `test_unsafe_prompts.py`, which also calls the hook.
A case whose decision moves is handled per Acceptance cases.
The other suites call module functions, and each phase rewrites the tests that call code it deletes:

- **Phase 1 rewrites the git unit tests.** The `test_units.py` cases that call the git functions become unit tests of the parser, the roles and the standard-spelling blocks.
- **Phase 3 rewrites two suites' imports.** `test_cloud.py` keeps its cases, which call `approve.is_segment_trusted`, and drops its `CLOUD_SPECS` import; `test_program_forms.py` calls `is_segment_trusted` in place of the checkers it calls directly.
- **`test_wrappers.py` runs unchanged.** The functions it imports stay.

## Decisions

Settled on 2026-12-05:

1. **Every list is an allowlist, except where a whole level is safe.**
   Each spec lists its program's subcommands and options, and an unlisted one goes to the spec's fallback.
   A subcommand safe with any option sets `any_options` and lists none, so an option the spec misses or a later release adds passes; the options before the subcommand (git's `-c` and `-C`) are still judged.
   Git's read-only subcommands take it (revised 2026-12-07).
2. **Config keys are an allowlist.**
   It is seeded from the keys in this machine's AI-verdict journal (`~/.claude/safe-compounds-journal.jsonl`) and hook log, and a key outside it prompts.
3. **Clustered short options are parsed.**
   The one parser reads a cluster such as `commit -am` from the spec's option list.
4. **The migration runs in three phases,** as Migration lists them.

Open in the phase 1 PR:

5. **`safe.directory` takes only a path where a command may write.**
   The journal seed set it to `*`, which tells git to run any repository's own config whoever owns it; the spec allows a path in the working directory or a trusted location, and `*` prompts.
6. **An unquoted wildcard in a git call blocks.**
   `git add *.py` blocks with a request to quote the pattern (`git add '*.py'`), which git matches itself; main approves it.
7. **`git checkout .` prompts.**
   The spec's `refuse_match` on checkout's pathspec sends it to a prompt, where main approves it.
8. **`read-tree --index-output` writes where a command may write.**
   Its `writes` role approves a path in the working directory or a trusted location, where main prompts on every use.
9. **Some forms that discard history or work stay approved, as on main.**
   Expiring or deleting reflog entries, dropping or clearing stashes, `update-ref -d`, `restore .`, and a checkout of a quoted wildcard pathspec or a `--pathspec-from-file` carry no role in the spec, so they keep main's approval.
   Giving them a `deletes` role makes each prompt, and is one data edit per form.
