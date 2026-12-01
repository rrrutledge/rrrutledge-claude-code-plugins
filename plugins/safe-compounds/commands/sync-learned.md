---
description: Propose command rules from the commands the AI judged, in the shared PR
---

Run `python "${CLAUDE_PLUGIN_ROOT}/tools/sync_learned.py"`.

It prints the rules it proposed and the PR it added them to.
When it prints nothing, there was nothing new to propose, or `gh` or the AI was unavailable and the batch waits for the next run; tell Russell which.
