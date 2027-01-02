# Send-confidence: scoring a draft

The stage gate logs every written outward draft it lets through and scores each one that has no slot left for Russell to fill.
A proposed reaction is scored by the script that proposes it (Reactions, below), and a pull request is scored as a code draft (Pull requests, below).
For a written draft, the drafting session supplies the reviewer's rule coverage and uncertain spots at mint (The session's part, below).
For a message, the scorer estimates how likely the draft is to need a change before Russell sends it, from the aspects of uncertainty described in `send-confidence/uncertainty-aspects.md`: how well the writing rules cover it, how much of its content the ask left open, whether its facts are backed, what's at stake, and how familiar the recipient is.
A written draft's score reaches Russell only through the weekly rollup's trend.
Scoring is fail-open: a failed judge call or a scorer exception never blocks staging or the review receipt.
What happens once he sends or discards a written draft is `learn-from-send.md`.

## Which sends go out on their own

`RECORDS` in `send-confidence/send_confidence_model.py` is the one list of what send-confidence may do without Russell: send an artifact, or act on a recommendation before he answers it.
An artifact on a record goes out when it passes the auto-send test (**The model and its weekly refit**, below) and its releaser finds nothing to hold it.
A pull request's holds are in the `send-confidence/code_confidence.py` docstring.
The comment above the table says how to add work to it, and the `going out without Russell` comment in `send-confidence/send_confidence.py` holds the path every type of sent artifact takes.
For a recommendation, `send-confidence/rule_decision.py` tells the session that made it whether to go ahead, and its docstring holds how each one is read and how its outcome is decided.
The `send-confidence/rule_choice.py` docstring says when his answer to one starts a learning session.

`send-confidence/processes.py` holds the track record of each regular process: how a draft gets its process (the module docstring) and what the record counts (`counted` and `records`).

## How the gate scores a draft

For a written draft, the gate logs every stage it lets through and writes a scored row, in a background process, for any draft whose content has none yet, so the stage goes through immediately.
`send-confidence/send_confidence.py`'s docstring holds what that process reads.

The scored row's draft id stays in the log, so the session records the outcome by the staged body file, per `learn-from-send.md`.
A message that reaches Russell through no stage command has nothing for the gate to see, so it has no row for `learn-from-send.md`'s outcome step to record against.

## Reactions

A proposed emoji reaction on Slack or in the default Gmail mailbox is a draft too, with message type `reaction`, where a written draft has type `words`.
The drainer's `reaction.py` stages it, since a reaction has no body file for the gate and no prose for a writing review (the REACTION-PROPOSAL section of the drainer's `providers/slack-provider.md` or `providers/gmail-provider.md` has the `propose` command, and its `engine/reaction-proposal.md` what follows it).
In a named Gmail mailbox, the `gmail` skill's `gmail.js --react` stages a draft instead.
Its kind is `reaction`, set by the stager rather than judged from text, and the snapshot names the emoji and the message it goes on.
No judge runs, so the stage scores at once, and the auto-send verdict decides whether the reaction goes out or goes to Russell (the module docstring of `send-confidence/send_confidence_model.py` holds how it is reached).
His answer is the outcome, one of three: approving the emoji as proposed counts as sent as-is, choosing a different emoji counts as a full edit labelled `different-emoji` with both emoji recorded, and declining is a discard.

## Pull requests

A pull request is a draft too, with message type `code`; the gate scores every PR a `gh pr create` opens, reading the ask from the session transcript, so a code review's mint takes no `--rule-coverage`.
`send-confidence/code_confidence.py`'s docstring holds what it measures and where its log lives, and `send-confidence/code-aspects.md` holds the judge's scales.
The same docstring holds what each PR outcome means, how it is decided, and what records it.

## The model and its weekly refit

`score` in `send-confidence/send_confidence_model.py` defines the fields of a scored row's `model` block, and `verdict` there holds the auto-send test.
The weekly refit is a plain-code job:

```
python "<this doc's folder>/../../send-confidence/refit.py" [--dry-run] [--json]
```

The refit needs PyMC (`pip install pymc`) and samples with nutpie when it's installed (`pip install nutpie`); scoring reads the file with plain arithmetic and needs nothing beyond Python.
`refit.py`'s docstring holds the full run, the models it writes, and where its records go.

## The session's part: rate coverage at mint

The one input only the session holds is the reviewer's rule coverage rating and uncertain spots, so they ride on the mint that already ends the review loop.
Invoke `writing-review` for its step 6 mint command, and add `--rule-coverage <1-5> --uncertain-spots-file <file>` to it.
`--rule-coverage` is the final round's rule coverage rating, and `--uncertain-spots-file` holds its list of spots the rules didn't settle (write the list to a file first).
The gate reads both off the receipt when the draft is staged.
