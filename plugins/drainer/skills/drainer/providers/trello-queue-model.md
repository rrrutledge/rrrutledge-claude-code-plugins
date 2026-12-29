# trello queue model - how cards enter and rank in the drain (adapter-facing)

This is the **poller/adapter-facing** half of the Trello provider: how the adapter reads config, decides which cards are startable, and ranks them.
A worker acting on one card never does any of this - it receives the card already selected, parsed (`contacts`, `channelLabel`, `initiative`), and ranked in its item JSON, so `trello-provider.md` (the worker-facing half) does not carry this.
Read this when changing the adapter (`trello-adapter.py`), the queue policy (`provider_base.band_rank`), or the config format.

## Config
- **Boards** - the single source of truth is `<repo>/trello-boards.yaml` (a `boards:` list of `{name, id}`), the same registry the `trello-outreach` skill reads.
  The drainer drains **every** board in it, so adding a board is a one-file edit.
  (Fallback: a `providers.trello.boards` list in `.claude/drainer.local.md` if no registry file exists.)
  - **Format the adapter parses:** the poller runs on bare stdlib Python (no PyYAML), so the adapter extracts boards by a fixed indent convention rather than full YAML - each board is `  - name:` at **two-space** indent with its `    id:` at **four-space** indent.
    Keep that shape.
    Any deeper per-board fields (`purpose`, `template_cards`, …) are free-form and ignored by the drainer.
- **Initiatives** - shared outreach programs many cards belong to.
  The **registry is the `initiatives/` folder** in the repo: one `initiatives/<slug>.md` per program (a file existing ⇒ the initiative exists - no central list to maintain).
  The file either holds the content inline or, via a `source:` frontmatter pointer, redirects to where the content lives (a Confluence/other URL).
  See `initiative-doc-template.md` (in this skill) for the two shapes - source-stub vs inline-content.
  A card is tagged with an initiative two ways (a per-card tag wins over the board default):
  - **Per-card** - a Trello **yellow label** (yellow is the initiative color).
    The adapter resolves it: label name → slug → `initiatives/<slug>.md`.
    The yellow label is held out of contact classification, so it's never mistaken for a contact name.
  - **Board default** - an `initiative: <slug>` field on a board entry in `trello-boards.yaml` (every card on that board inherits it - best when the whole board is one program).
    The four-space `initiative:` field is parsed by the adapter alongside `id`.
    The adapter writes the resolved slug as `initiative` on the item.
    See `trello-provider.md`'s INITIATIVE-LOOKUP for how the worker loads the content and STAGE-PLAYBOOK for the generic per-stage activity.
- **Initiative hold:** an initiative doc whose front matter carries an inline list `hold_lists: [A, B, ...]` holds that initiative's cards on those lists out of the queue, matched case-insensitively against the whole list name.
  Enumerate leaves a held card out, and nothing is written to it, so it keeps its own Start.
  The reconcile still counts a held card as outstanding, so a held card whose worker exited without CLEAR is re-queued, waits out the hold in enumerate, and dispatches once the hold lifts.
  The adapter re-reads `initiatives/` on every enumerate, so deleting the line releases every held card on the next cycle.
  `initiative-doc-template.md` covers when an initiative uses it.
- **In-progress lists:** a four-space inline list `in_progress_lists: [A, B, ...]` on a board entry in `trello-boards.yaml` names that board's in-progress lists, matched case-insensitively against the card's list name.
  A card on one of them is pinned above neutral (see ENUMERATE).
- Drainer knobs in `.claude/drainer.local.md` → `providers.trello`:
  - `skip_lists` - terminal/parking lists to ignore (e.g. Abandoned, Finished, Adopted, Templates).
  - `skip_labels` - labels whose cards are suppressed (default `[Blocked]` → hides ⛔ Blocked cards).
    Matched as a case-insensitive substring, so `blocked` catches `⛔ Blocked`.
  - `status_labels` - dependency-state labels held out of contact classification (default `[Blocked, Waiting]`), so a ⛔/⏳ label is never read as a person's name.
  - `label_vocab` - `{channels: [...], features: [...]}`; any label not in those is a contact name.
- Credentials: `TRELLO_API_KEY` / `TRELLO_TOKEN` in the environment (used by the `trello` skill).

## ENUMERATE
Via the `trello` skill, list cards across the configured boards that sit in an **active** list (not in `skip_lists`), are **not** wearing a `skip_labels` label (⛔ Blocked), are **not** on a list their initiative holds (see Initiative hold under Config), and are **startable** - Start now-or-earlier, or no Start at all.
A future Start is the only per-card way to hold a card back.
Within its bands a card ranks by date, most recent first.
A job application not yet in progress (a job-search card with no `👤 Contact` label, off its board's in-progress lists) ranks by the day on its `Posted: YYYY-MM-DD` desc line, read as noon UTC.
Every other card, and an application with `Posted: unknown` or no such line, ranks by its **Start date** (its go-live), and an undated card by its **creation date** (decoded from the card's ObjectId).

Rank is `(priority band, due rank, level band, referral band, date)`, all descending - due rank is zero everywhere but the due band, level breaks ties within a band, referral breaks ties within a band+level, date breaks ties within a band+level+referral.
The order of the bands and the due rank is defined in exactly one place, `provider_base.band_rank`, which both this adapter's enumerate and the poller's cross-source sort call; to reorder the queue (e.g. put referral back ahead of level), change the tuple there.
A Job Search Outreach card's band reflects its card type.
A **person follow-up card** carries the **`👤 Contact`** label and is pinned to the **top band**, above the due band and neutral, so a live contact thread is worked ahead of email/Slack and every application - following up with an existing contact is the highest-value move.
A card on one of its board's **in-progress lists** is pinned to that same band once its Start arrives, whatever its labels, so a live application is worked ahead of the inbox.
A card wearing the **`💰 Money`** label, meaning money owed or paid, is pinned to that same band, whatever its other labels.
A **P1 Director-or-above card** (desc level `Director/VP-level`) is pinned there too, with or without posted pay.
A **P1 people-manager card whose posted pay reaches the floor** is pinned there as well: its desc carries `Manages people: yes` and its `Comp:` line's highest dollar figure is at least the adapter's `_PAY_BAND_FLOOR` ($250K).
A P2/P3 Director or well-paid manager keeps its P-tier band, so it still waits behind the inbox and every P1 card, whatever its level or pay.
A people manager with no posted pay, or pay under the floor, is not pinned: it keeps its P-tier band and sits at the neutral level, interleaved with email by date (see the level band below).
An **application card** carries a **priority label** named exactly `P1`, `P2`, or `P3` (optionally with a 🎯 prefix), written by the job-board poller (personal-ai-pod `job-board-poll.js`): `P1` stays **at** the neutral band, interleaved with email by date, while `P2`/`P3` sit **below** it.
The bands, highest first, are the top band (the pins above), the **due band**, neutral (mail, Slack, ordinary cards, a plain P1), then P2, then P3.
A card with a Due date that is not marked complete, a Start that has arrived, and a Due within one week from now is in the due band; the adapter reads the card's `due` and `dueComplete` fields.
An overdue Due counts as within the week.
A card whose Due is more than a week away ranks like a card with no Due.
Cards in the due band run soonest Due first, an overdue card ahead of one due later.
A card takes the highest band it qualifies for, so a top-band card with a Due date stays in the top band, and a plain P1 or P2/P3 role with a Due within the week moves up into the due band.
A board without these labels, desc lines, or `in_progress_lists` orders purely by Start or creation date.
The band each tier maps to - and how to change it - is defined in one place, the adapter's `_PRIORITY_BAND`.

A card's level band comes from its `desc`: `job-board-poll.js` writes a `Priority: P<n> · <category> · Director/VP-level` or `· IC-level` line into every Job Search Outreach card it scores, plus a `Manages people: yes` line when engineers or engineering managers report to the role and a `Comp: up to $<N>K/yr (posted)` line when the posting states pay.
The poller only records these facts; this model alone decides what they rank.
Level-0 is the shared neutral level email/Slack and ordinary Trello cards also carry, so a card whose desc contains `Director/VP-level` or `Manages people: yes` (or carries no priority line yet) resolves to that same neutral level and interleaves with mail by date; a P2/P3 `IC-level` card that manages no one drops to level -1 and waits behind its priority band's neutral-level items - see the adapter's `_level_band`.
Every P1, individual contributors included, sits at level 0, so a P1 that is not pinned above the inbox interleaves with email by date.

The referral band comes from a **`🤝 Referral` label** (a role at a company where someone in Russell's network will refer him): it breaks ties within a band+level, lifting a referral role ahead of a cold one of the **same level** - but a leadership role without a referral is still worked before an IC role even with one, because level leads referral.
See the adapter's `_referral_band`.
The `Laptop only` label keeps a card's next worker on this computer (`engine/poller-core.md`, "Workers on another computer"); the adapter takes it off once that worker opens.
The priority, referral, `Laptop only`, and 👤 Contact labels, like ⛔/⏳ status labels, are held out of the contact parse so none is read as a person.

Build a stable id: `trello-<card-name-slug>-<last6 of cardId>-<startYYYYMMDDHHMM|nodue>` where the stamp is the card's Start to minute precision, or the fixed sentinel `nodue` when it has none.
That stamp is part of the id on purpose: a card recurs every cycle (a nudge or CLEAR bumps its Start out), and seen-state keeps a drained id forever, so without the stamp a card would be marked seen on its first drain and never resurface.
Carrying the time-of-day and not just the date lets a deliberate same-day reschedule (morning to afternoon) mint a fresh id and dispatch again that day, while a card at its default creation time keeps one id per calendar day.
Parse each card's labels with `label_vocab` into channel / features / contacts (⛔/⏳ status labels are held out) so the worker knows where the conversation lives, and resolve the card's `initiative` (the initiative-colored label's slug, else the board default).
