# Send-confidence: scoring an outward draft

The stage gate scores every written outward draft it lets through, and a proposed reaction is scored by the script that proposes it (Reactions, below); the drafting session supplies the reviewer's rule coverage and uncertain spots at mint, below.
The scorer estimates how likely the draft is to need a change before Russell sends it, from the aspects of uncertainty described in `send-confidence/uncertainty-aspects.md`: how well the writing rules cover it, how much of its content the ask left open, whether its facts are backed, what's at stake, and how familiar the recipient is.
A written draft's score reaches Russell only through the weekly rollup's trend.
**A draft holding a slot for Russell to fill gets no score**, since it can't go out as written; it is logged so its send can still teach a voice lesson.
Scoring is fail-open: a failed judge call or a scorer exception never blocks staging or the review receipt.
What happens once he sends or discards the draft is `learn-from-send.md`.

## Which sends go out on their own

This section lists every send that send-confidence releases without Russell, and a new kind is recorded here.

- **A proposed Slack reaction** that passes the auto-send test (**Reactions**, below).

## How the gate scores a draft

The gate logs every stage it lets through and scores any draft whose content has no score yet, in a background process, so the stage goes through immediately.
That process builds the whole context itself:

- **From the stage command:** the channel, recipient, thread, and account.
- **From the review receipt:** the final `writing-review` round's rule coverage rating and the spots the rules didn't settle.
- **From the session transcript:** the ask (every message Russell or the seed typed), the inputs (the tool results the session saw), and the count of his turns after the first.
- **From the send-confidence log:** familiarity, as the number of other sessions that staged a draft to the same recipient.

The scored row's draft id stays in the log, so the session records the outcome by the staged body file, per `learn-from-send.md`.
A script that sends from inside its own process, where no PreToolUse hook fires, hands its stage to the gate with `verify_gate.py stage <body-file> --meta <meta.json>`.
The meta file carries the channel, recipient, and thread, plus the script's own ask and inputs in place of a transcript; the command scores before returning, so the script can record the outcome right after.
The drainer's acknowledgement sweep does this for every ack.
A message that reaches Russell through no stage command has nothing for the gate to see, so it goes unscored and has no row for `learn-from-send.md`'s outcome step to record against.

## Reactions

A proposed Slack emoji reaction is a draft too, with message type `reaction`, where a written draft has type `words`.
The drainer's `slack_reaction.py` stages it, since a reaction has no body file for the gate and no prose for a writing review (the drainer's Slack provider, REACTION-PROPOSAL, has the commands).
Its kind is `reaction`, set by the stager rather than judged from text, and the snapshot names the emoji and the message it goes on.
No judge runs, so the stage scores at once, and the model's auto-send verdict decides whether the reaction goes out or goes to Russell.
His answer is the outcome, one of three: approving the emoji as proposed counts as sent as-is, choosing a different emoji counts as a full edit labelled `different-emoji` with both emoji recorded, and declining is a discard.
A reaction the model sent on its own stays out of the fit until Russell undoes it, since he never ruled on it; the undo records a discard, which counts against it.

## The model and its weekly refit

Each scored draft carries a `model` block, its score under the live coefficient file; `score` in `send-confidence/send_confidence_model.py` defines the block's fields and the auto-send test.
The coefficient file comes from the weekly refit, a plain-code job:

```
python ~/.claude/plugins/cache/*/document-authoring/*/send-confidence/refit.py [--dry-run] [--json]
```

The refit needs PyMC (`pip install pymc`) and samples with nutpie when it's installed (`pip install nutpie`); scoring reads the file with plain arithmetic and needs nothing beyond Python.
`refit.py`'s docstring holds the full run, and every run appends its record to `refit-runs.jsonl` in the send-confidence log directory for the weekly report.

## The session's part: rate coverage at mint

The one input only the session holds is the reviewer's rule coverage rating and uncertain spots, so they ride on the mint that already ends the review loop.
Invoke `writing-review` for its step 6 mint command, and add `--rule-coverage <1-5> --uncertain-spots-file <file>` to it.
`--rule-coverage` is the final round's rule coverage rating, and `--uncertain-spots-file` holds its list of spots the rules didn't settle (write the list to a file first).
The gate reads both off the receipt when the draft is staged.
