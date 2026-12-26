# Proposing a reaction

A reaction goes through send-confidence like a written draft, and the auto-send verdict decides whether it can go out without Russell (`send-confidence.md`, Reactions).
Whether a message gets a reaction follows worker-core step 3's "Do the work a message implies first" and `message-rules`' **Acknowledge with the channel's native reaction**, which also says what each emoji tells the sender; choose the emoji by it.
The provider's REACTION-PROPOSAL section has the `propose` command, and the drainer's `reaction.py` script does everything after that.

- **`auto_sent` true:** the auto-send test passed, and the script already added the reaction.
  List the reaction among what you did.
  When the reaction and the work in worker-core step 3 were the whole of what the item needed, close out per worker-core §6a with `disposition` `advanced`, recording the printed `draft_id` per `auto-handle.md` step 4's `autoSent` list.
- **`auto_sent` false:** present the reaction to Russell like a staged draft, with the emoji and the message's permalink, and wait for his answer.
  When more than one emoji fits, propose the best one and name the others as alternatives he can pick.
  When the output carries an `error`, or a `waits` saying a reaction may already have gone, tell him, and check that no reaction went before running `approve`.
  Record his answer with the printed `draft_id`:
  - **He approves:** `reaction.py approve --draft-id=<id>`; this adds the reaction.
  - **He picks a different emoji:** the same `approve`, adding `--emoji=<his pick>`.
    When he already added it himself in Slack, run this too, so his pick is recorded.
    When he already reacted himself in Gmail, `discard --moot` instead, since `approve` would send a second email.
  - **He declines:** `reaction.py discard --draft-id=<id> --reason="<why, in one phrase>"`, adding `--moot` when he answered the matter some other way.
  - **No `draft_id` printed:** the reaction wasn't staged (the printed `staged` says why); on approval, run `approve` as the provider's section says.
