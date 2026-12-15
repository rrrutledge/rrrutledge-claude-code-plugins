# safe-compounds: block rules as data

## Goal

A new block that says "this program, these subcommand words, this flag: use that form instead" is one entry in a JSON file plus one test case, with no new Python.

Russell's request: "Is there a way, like, with these blocks to have them kind of more config driven instead of having to write new code each time?"

## Decision for Russell

**Should the two `tofu` flag blocks move into the data file too?**
They are `tofu show -json` and `tofu plan -state-out`/`-backup`.
The handoff brief says "Behavior must not change for existing blocks; the corpus is the spec", and moving them blocks both commands behind a wrapper such as `timeout 60`, where they prompt today, with the same redirect the unwrapped command gets.
One existing test case changes its expected result from PROMPT to BLOCK: `timeout 60 tofu plan -state-out=x`.
I recommend moving them: the redirect is right for the wrapped command too, and about 45 lines of code go away.
The rest of this plan assumes yes.

## What an entry looks like

```json
{
  "program": ["glab"],
  "words": ["mr", "note"],
  "flags": ["-m", "--message"],
  "unless": ["create", "delete", "draft", "list", "reopen", "resolve", "update", "--resolve", "--unresolve"],
  "why": "glab runs this as `mr note create`, but the check that approves a comment Russell asked for reads only the spelled-out form",
  "message": "BLOCKED: `glab mr note <mr-id> -m \"text\"` posts a comment without naming the subcommand. Spell it `glab mr note create <mr-id> -m \"text\"` ..."
}
```

An API block names the call's methods and endpoint path instead of words and flags:

```json
{
  "program": ["glab"],
  "api": [{"methods": ["PUT", "PATCH"], "path": "projects/<project>/merge_requests/<n>"}],
  "why": "`glab mr update` names each change as a flag, so the hook can read it",
  "message": "BLOCKED: \"glab api\" is sending a PUT/PATCH to a merge request. Edit it with `glab mr update <iid>` ..."
}
```

The keys:

| Key | Meaning |
|---|---|
| `program` | the program names the entry covers |
| `words` | the subcommand words, first after the program once leading flags are skipped |
| `flags` | the call carries one of these, as `-m x`, `-mx`, `--message x` or `--message=x` |
| `flag_value` | the flag's value is exactly this text, as `-` is for `glab mr update -d -` |
| `unless` | the block is off when any word of the call before `--` is one of these |
| `api` | the methods and endpoint paths of a `gh api` or `glab api` call |
| `why` | the reason for the block |
| `message` | the text Claude sees; `{flag}` becomes the flag that matched |

In a path, `<n>` is a number, `<rest>` is anything further down, and any other `<name>` is one segment.

## Where it lives

The entries go in `safe_compounds/blocks.json`, and `safe_compounds/blocks.py` reads them, with the format defined in its docstring.
`tool_rules.json` with `rules.py`, and `transcript_approvable.json` with `transcript_approval.py`, are arranged the same way.

A program with a spec in `specs/` keeps its blocks there as `"on_use": "block"`; git is the only one today.
`glab` can't use a spec: one would take over every `glab` call and send each form it doesn't list to a prompt.

## Blocks that move

Eleven blocks move, with their messages unchanged:

- **`gh api`:** a write to the Contents API, and a posted comment.
- **`glab api`:** a draft note write, a comment write, and a merge request edit.
- **`glab mr`:** `note` with no subcommand, and `update` with a description from `-`.
- **`claude`:** a flag that starts a session or grants permissions, and `agents` without `--json`.
- **`tofu` and `terraform`:** `show -json`, and `plan` with `-state-out` or `-backup`.

Git's blocks stay in `specs/git.json`.
The rest stay in code, because they read more than words, flags and an endpoint: quoting and redirection, where a file or folder sits, or which script an interpreter runs.

## What changes for a command

These commands prompt today and will be blocked with the existing redirect:

- **API calls behind a wrapper:** `timeout 60 gh api ...` and `timeout 60 glab api ...`, for the five API blocks.
- **`tofu` calls behind a wrapper:** `timeout 60 tofu plan -state-out=x` and `timeout 60 tofu show -json`.
- **Comment writes with `--input` or `-H`:** a `glab api` comment write that takes its body from a file or sets a header.
- **Attached draft-note fields:** a `glab api` draft note write spelled `-fnote=x` or `--field=note=x`.
- **A flag ahead of the subcommand:** `glab --repo=g/p mr note 5 -m x`.

One goes the other way: `glab mr update 10 -yd -`, with `-d` bundled behind another flag, is blocked today and will prompt.

A command holding two blocked forms shows one form's message, and which of the two it shows may change.

## The work

The change is three steps, in this order:

1. **Make one reader for API calls.**
   `_parse_api_call` in `commands.py` splits in two: a reader that knows every `gh` and `glab` flag that takes a value, and a check, used only when approving a call, that refuses any flag not on the approval list.
   The block table uses the reader, so `glab api -X PUT --input body.json projects/1/merge_requests/5`, with its flags ahead of the endpoint, is still blocked.
   `_glab_api_calls` in `enforce.py`, which reads the HTTP method a second way, is removed.
2. **Add `blocks.json` and `blocks.py`,** and have `enforce_bash` call them once in place of the eleven detectors.
   `gh` endpoints still go through `gh_api_path`, which handles doubled slashes and full URLs.
3. **Point the instructions at the table.**
   `investigate-prompt.md` tells each investigation session to write a block rule in `enforce.py`; it will name `blocks.json` first, a program's spec where it has one, and code for a shape neither holds.
   The README's "Adding a safe command" table gets a row for blocks, and its mentions of the removed detectors point at the entries.

The change removes about 90 lines net.

## Proof

These checks show that only the changes listed above happen:

- **The existing corpus passes,** with the one `tofu plan` case above changed.
- **Every entry needs a test case.**
  A new test fails when an entry in `blocks.json` has no BLOCK case in the corpus that it fires on, or carries a key the reader doesn't know.
- **Each change listed above gets a corpus case,** and so does a flag ahead of the endpoint.
- **The Contents API unit tests move** from the removed detector to the table's reader.
- **A one-off comparison** runs main and the branch over every Bash command in the corpus and checks that the messages match word for word outside the changes listed above.
