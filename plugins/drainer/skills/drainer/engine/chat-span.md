# drainer chat span - one captured conversation can hold several asks

The part of `engine/worker-core.md` for a chat source (Slack, Teams), which keys one item per conversation: a DM, a group chat, an unread channel, a subscribed thread.
Section numbers here are worker-core's.
The item stands for the **whole unread span**, every message waiting since the user's last read, rather than the single message it is keyed to.

## Group the span, then handle each group
Start by grouping the unread messages into distinct asks.
Messages that are one train of thought (someone typing fast, or refining the same request across a few lines) are a single ask; messages on different topics are separate asks.
Topic decides it, and timestamps break ties: messages seconds or minutes apart lean toward one train of thought, and a gap of hours or days leans toward separate asks.

Handle **each group as its own unit**, exactly as you would a standalone message or email: apply §2's done test to that group, do the work, draft any reply.
On a Slack source, the Slack provider's DRAFT-MODE holds how each group's reply is targeted.

The item meets §2d's bar once **every** group is accounted for as §2d defines it, and your reply covers every ask that is Russell's to answer.
For a span of several asks, that can land as late as step 6.

## Clear only after the whole span
Clearing advances the read cursor, which drops **every** unread message under the one the item is keyed to, and they will not resurface.

- **Teams:** clear once every group is accounted for; until then, leave the item un-cleared so it comes back around.
- **Slack:** the poller marked the conversation read when it launched you, so your open session is the only tracker of the asks; finish or track every group before you close.
