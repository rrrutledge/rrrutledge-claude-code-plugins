# safe-compounds: judge commands from per-program spec data, starting with git

## Goal

Judging a new command, option, or config key becomes a data edit in one file per program.
A behavior that more than one command or subcommand needs is written once, in a shared engine, and every program's data uses it by name.
Each behavior has one home: the spec entry that sets it, or the docstring of the one check that implements it.

## What the code holds today

Six separate rule vocabularies judge programs that are safe in only some forms, each with its own argument reading:

- **`tool_rules.json` rules in `rules.py`:** `subcommands`, `unless_flags`, `paths_inside_repo`, with its own flag matcher.
- **`SUBCOMMAND_SPECS` table in `commands.py`:** `trusted`, `conditional`, `specials`, `segment_specials`, `segment_check`, `output_check`, which takes the first non-flag word as the subcommand.
- **Cloud nested specs in `cloud.py`:** closed `value_flags` and `bare_flags`, a `guard`, with its own `_flag_span`.
- **`WRITER_SPECS` table in `program_forms.py`:** `valued`, `outputs`, `refuse`, `positional_outputs`.
- **Per-program checkers in `program_forms.py`:** pandoc, decktape, yt-dlp, snyk, trivy, grype and claude each restate the same three sets (options that take a value, options that run a program, options that write a file) as module constants plus a function.
- **Git's bespoke functions in `commands.py`:** about 380 lines of force-push and delete detection, output paths, new-repo targets, `-c` keys, and program-naming options, each parsing arguments its own way.

Abbreviated long options and clustered short options are handled in five places, each slightly differently.
That is why #1743 and #1747 touched so many places, and why two false prompts remain: a push option's value containing `d` reads as a delete, and a clone short option's value containing `u` or `c` reads as a program option.

## Gaps reproduced on 2026-12-05

Each of these was reproduced on current main with `tools/explain.py trace` against a throwaway local repo.
The repo is public, so the exact command lines stay in a local `.tmp/` file, and the cases below are named by kind.

- **G1: some subcommands run programs unchecked.**
  Three git subcommands have an option or mode that runs a program, and none is checked.
- **G2: `git config` writes keys later calls act on.**
  `git config` can write a key that a later approved call acts on.
- **G3: `-c` goes unchecked on most subcommands.**
  `-c` can set a program-naming key on subcommands outside the six that #1747 checks.
- **G4: bash expansion can change the subcommand.**
  Bash expansion before the subcommand can change which subcommand runs from the one the checker reads.
- **G5: a compound command's live check goes stale.**
  A live check in a compound command reads state that an earlier segment of the same command changes.
- **G6: a wrapped command is judged on rebuilt text.**
  Reproduced only toward extra prompts: a quoted word under `timeout` is judged as if unquoted, and prompts where the same call alone is approved.
- **G7: the live branch lookup runs in the hook's own folder.**
  Found while reproducing G5: the read-only git calls behind a remote branch delete run where the hook process starts, which can differ from the folder the command runs in.

## Design

### One spec file per program

Each program gets `safe_compounds/specs/<program>.json`.
A spec states the program's subcommand tree and options, and gives each risky option or positional a **role** from a closed vocabulary.
JSON keeps the specs writable by `tools/sync_learned.py`, and each entry's `why` field holds what a code comment would.

A spec entry's shape, shown with a push option #1747 already refuses:

```json
{
  "program": "git",
  "option_style": "getopt_long",
  "fallback": "prompt",
  "global_options": {
    "-C": {"value": "required", "role": "chdir"},
    "-c": {"value": "required", "role": "sets_config"}
  },
  "subcommands": {
    "push": {
      "effect": "reversible",
      "options": {
        "--receive-pack": {"value": "required", "role": "runs_program",
                           "why": "names the program git runs on the remote end"},
        "-o --push-option": {"value": "required"},
        "-d --delete": {"role": "deletes", "check": "remote_branch_held"}
      },
      "positionals": [{"name": "remote"}, {"name": "refspec", "repeat": true, "check": "refspec"}]
    }
  },
  "config_keys": {"settable": ["user.name", "user.email"]}
}
```

### The engine applies every shared concept

One engine reads any spec, so these hold for every program with no per-program code:

- **Judge the words bash hands over.**
  The engine judges the words bash hands the program (`shell.bash_words`); a segment whose words it can't be sure of prompts.
  A wrapper hands the engine the words of the command it runs, so `wrappers.join` goes away.
  This closes G4 and G6.
- **One parser reads every option.**
  It reads options the way the spec's `option_style` says: `getopt_long` takes clustered short options, attached values, `--name=value`, and any unambiguous prefix of a long option, and everything after `--` is positional.
  An option the spec gives a value consumes the next word as that value.
  This closes the two false prompts.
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
  `requires_any` on a subcommand lists options of which one must be present, which expresses `clean` (dry run only) and `apply` (a report option only) as data.
- **Live checks see the command's own state.**
  A check that reads live state (a repo's refs, a running process) holds only when every earlier segment of the same command has `effect: read`, and it runs in the folder the command runs in.
  This closes G5 and G7.

### Named checks hold what data can't

`safe_compounds/checks.py` holds a registry of functions a spec names in `check`, each taking the parsed call and returning a verdict with its reason.
Git keeps three: `remote_branch_held`, `refspec` (a `:ref` delete or a `+ref` force), and `reset_hard_remote`.

### Where a refusal goes

A role refusal always prompts (or blocks, where the entry says so).
Anything else a spec doesn't pass, an unlisted subcommand or option, goes to the spec's `fallback`: `prompt`, or `ai` for the AI judge of that one call.
This replaces the README's "Rule or code" split with one field, so `tool_rules.json` and the program-form checkers share one home.

### How the docs point at the specs

With each behavior's home set as the Goal says, the rest of the docs point there.
The `why` of the entry that refused a call is the reason the hook logs and an investigation reads.
The README describes the engine and the role table once and points at `specs/` for what each program allows.
`investigate-prompt.md` and the daily lessons prompt point at the spec file of the program in question.

### Adding a command

Each common addition is one data edit:

- **An option that runs a program:** one entry with `"role": "runs_program"` and its `why`.
- **A config key safe to set:** one string in `config_keys.settable`.
- **A subcommand that only reads:** one entry with `"effect": "read"`.
- **A program with no spec yet:** one new spec file, its skeleton generated by `tools/spec_skeleton.py` from the program's `--help` output, with a person or session assigning roles.

## Migration

Each phase is one PR that keeps every existing corpus case's decision, adds the acceptance cases it closes, and deletes the code it replaces.

1. **Engine and git.**
   The parser, the roles, the bash-words and live-check rules, `checks.py`, `specs/git.json`, and `tools/spec_skeleton.py`.
   `GIT_SPEC` and the git functions in `commands.py` go.
   Closes G1 through G7 and the two false prompts.
2. **Package managers and `tool_rules.json`.**
   npm, yarn, pip, pnpm, bun, schtasks, reg, wevtutil and every `tool_rules.json` entry become spec files, and `tools/sync_learned.py` writes its proposals into them.
3. **Cloud CLIs and program forms.**
   The `cloud.py` specs, `WRITER_SPECS`, and the pandoc, decktape, yt-dlp, snyk, trivy, grype and claude checkers become spec files.
   What stays in code becomes named checks: rm's repo-sized delete, awk's program text, kill's process lookup, and the kubectl and terraform guards.
   gh and glab follow once their API-body judging has a role of its own.

## Acceptance cases

Phase 1 ships with these corpus cases:

- **Each reproduced gap gets a case:** G1 through G7 each get a corpus case expecting a prompt (G6 expecting the same decision as the unwrapped call).
- **The two false prompts get approved:** a push option value containing `d` and clone short-option values containing `u` or `c` are approved.
- **No other corpus decision moves:** the full existing corpus passes unchanged.

## Open decisions

Three choices need your call:

1. **Closed options for git (recommended) or open.**
   Closed means every git subcommand's options are listed, which `tools/spec_skeleton.py` generates from `git <subcommand> -h`; an unlisted option prompts, matching the allowlist in the README's Philosophy section.
   Open would keep today's behavior, where any option not marked risky passes, with a smaller first PR.
2. **Config keys as an allowlist (recommended) or a list of program-naming keys.**
   An allowlist seeded from the keys in this machine's AI-verdict journal (`~/.claude/safe-compounds-journal.jsonl`) and hook log prompts on any key git adds later.
3. **Migrate in three phases (recommended) or git alone.**
   Phases 2 and 3 are where the size savings land; git alone fixes the gaps.
