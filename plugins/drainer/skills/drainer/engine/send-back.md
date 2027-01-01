# drainer send-back - returning work from a computer Russell is never at

Your seed names this file because this session runs on a computer that takes the drainer's overflow.
Russell reads and answers this session from another computer, the one the work goes back to.

**Send the work back as soon as its next step needs Russell at this computer.**
That covers a browser gate he has to clear in this computer's browser, and any page here you would otherwise leave open for him to look at, fill in, or press.
It applies however far the work has come, and in a session he has already talked in.
Here it takes the place of three things: parking the gate per `browser-gate.md`, parking the step for a session mode, and keeping the session open for his part (worker-core §6b).

Send the work back too when this computer lacks a file, mailbox, credential, or program the work needs.
When what's lacking wouldn't change the outcome, carry on and report what went unchecked.

An answer he can give in this session, and a draft he can open from any computer, stay here.

## How to send it back

1. **Tell him, if he has talked in this session**, what needs him or is missing, and that the work opens again on his usual computer.
2. **Write the notes** to a `.tmp/` file, for each item you hold: what you found, what you did, what he said, what is staged and where, and what is left.
   The next session has these notes and the original item, so copy in whatever it needs from a file or page on this computer.
3. **Close your browser tabs** per worker-core's "Close silently", step 4.
4. **Send it**, as your last act, since this closes the session:
   `python <skill>/scripts/send-back.py --runtime-dir <runtime_dir> --notes-file <path>`
   Add one `--done <id>` per item you already finished or handed to another session, so it stays as it is.
   When the script says nothing was sent and running it again doesn't help, keep the session open and tell him what is left and that it is waiting on this computer.

A session you hand work to from here runs on this computer too, so do browser work in this session, and name this file's path in the brief.
When you hold several items, list in the brief the ids of the ones you keep, for it to name with `--done` if it sends its work back.
When you launch that session with `--resume-me`, tell it in the brief to resume you as soon as a step needs Russell at this computer.
Then send the work back.
