# drainer batch - several captured items in one worker session

The branch of `engine/worker-core.md` for a seed that lists several captured items: needs-you items the poller launched together because they share a conversation key (poller-core, "One conversation, one worker").
Section numbers (§) here are worker-core's.
Run its steps 0-7 across the batch in this shape:

1. **Check every item before drafting any.**
   Run §2's situational check on each item first, reading each one's own `triage` and `kind`, so you know which ones are routine and which carry news or an ask to carry out (a `work-then-reply` item takes §3's work before its draft).
2. **Draft each kind of message once.**
   Group the items by the kind of message each needs and draft each kind once.
   Then stage one draft per reply the items need: items in one thread take one reply that answers them all, and items addressed to different people each take their own draft, personalized from that item's own record.
3. **Handle the exceptions on their own.**
   An item whose check turned up a newer message on its thread, from the contact or from Russell, or anything else that breaks the pattern, gets its own handling within the batch, and the final message leads with those items, ahead of the routine ones.
   When one item's work meets §3's handoff test, hand that one item off, which keeps it live under the handoff session.
4. **Report the batch as one table.**
   The final message (§1) is one table with a row per item: the item and its deep link, what the check found, its staged draft's link, and what Russell needs to do.
5. **Clear each item on its own**, when its own scope is accounted for (§2d), whatever the rest of the batch is doing, through your provider's CLEAR.
   A partly finished batch then records exactly the items that finished.
