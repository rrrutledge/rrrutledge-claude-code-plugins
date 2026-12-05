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
  "config_keys": {"settable": ["user.name", "user.email"]}
}
```

### Normalize or block

Each program has one standard spelling the shapes read, and the engine BLOCKs any other spelling of a form that has one, with a message giving the standard spelling.
The message is built from the spec, so it names the full option or the rewritten command.
For git that means:

- **Abbreviated long options block.**
  A prefix of a listed long option (`--rec` for `--receive-pack`) blocks with the full name.
- **A `:branch` refspec delete blocks.**
  It blocks with the `--delete <branch>` spelling, which the delete role reads.
- **Words bash would rewrite block.**
  A brace group, glob, or other expansion among a spec program's options and subcommand blocks with a request to write the words out (closes G4).
- **A live-checked call runs alone.**
  A call whose approval reads live state, inside a compound command or a wrapper, blocks with a request to run it as its own command (closes G5).
- **`git apply` reads as a normal subcommand.**
  Its whole-command pattern goes; `apply` takes listed options like any subcommand.

A form keeps code only when no spelling makes its safety visible in the words: a live lookup, or a program text to parse.

### The engine applies every shared concept

One engine reads any spec, so these hold for every program with no per-program code:

- **Judge the words bash hands over.**
  The engine judges the words bash hands the program (`shell.bash_words`).
  A wrapper hands the engine the words of the command it runs, so `wrappers.join` goes away (closes G6).
- **One parser reads every option.**
  It reads clustered short options, a value attached to a short option, `--name=value`, and `--name value`, and everything after `--` is positional.
  An option the spec gives a value consumes the next word as that value, which closes the two false prompts.
- **Unlisted options go to the fallback.**
  An option the spec doesn't list goes to the spec's `fallback`.
- **Every risky option gets a role.**
  Each role has one engine behavior, and an option or positional that runs a program carries `runs_program`, which closes G1:

  | Role | Engine behavior |
  |---|---|
  | `runs_program` | prompts |
  | `loads_code` | prompts (the value names a file the program reads as code or configuration) |
  | `writes` | the value must be a place a command may write (`_dest_allowed`) |
  | `new_repo` | the folder must be in the working directory or a trusted location |
  | `deletes`, `forces` | prompt, unless the entry names a `check` that passes; `"on_use": "block"` with a `message` blocks instead |
  | `sets_config` | the `key=value` goes to the config-key rule below |
  | `chdir` | later relative paths and live checks are read from this folder |

- **One rule judges every config key.**
  Every route that sets a config value (`-c`, a clone's `--config`, a write by `git config`) resolves to a key and a value, and the key must be in the spec's `config_keys.settable` allowlist.
  This closes G2 and G3 for every subcommand at once.
- **A subcommand can require an option.**
  `requires_any` on a subcommand lists options of which one must be present, which expresses `clean` (dry run only) and `apply` (a report option only).
- **A value can be held to a pattern.**
  `match` and `refuse_match` on an option or positional hold its value to a pattern, which expresses `reset --hard` to a remote branch, `checkout` refusing `.`, and pandoc's Lua formats.
- **Live checks read where the command acts.**
  A check that reads live state reads it from the place the command acts on (closes G7).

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
- **A config key safe to set:** one string in `config_keys.settable`.
- **A subcommand safe as listed:** one entry under `subcommands` with its options.
- **A program with no spec yet:** one new spec file, its skeleton generated by `tools/spec_skeleton.py` from the program's help output for each subcommand, with a person or session assigning roles.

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

1. **Every list is an allowlist.**
   Each spec lists its program's subcommands and options, and an unlisted one goes to the spec's fallback.
2. **Config keys are an allowlist.**
   It is seeded from the keys in this machine's AI-verdict journal (`~/.claude/safe-compounds-journal.jsonl`) and hook log, and a key outside it prompts.
3. **Clustered short options are parsed.**
   The one parser reads a cluster such as `commit -am` from the spec's option list.
4. **The migration runs in three phases,** as Migration lists them.
