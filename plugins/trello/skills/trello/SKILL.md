---
skill: trello
description: "Use for ANY Trello read or write: cards, comments, labels, checklists, lists, blocking. Never call the REST API directly."
instructions: |-
  ## Trello client

  This is the Trello API client for any Trello board.
  Every Trello read and every Trello write goes through `trello_utils.py` here: cards, comments, attachments, labels, checklists, lists, and the blocking model.
  It owns the mechanics - credentials, the base URL, a bounded request timeout, and read-after-write
  verification - so a caller never handles any of that itself.

  Reach for `trello_utils` from a `.tmp/` Python script (or the drainer's adapter, which imports it):
  call `get_trello_session()` once, then a typed wrapper, or `trello_request()` for anything without a
  wrapper yet.

  **Talk to Trello only through `trello_utils`, never the REST API directly.** No `curl`, `fetch`, or
  `WebFetch` to `api.trello.com` - the credentials sitting in the environment make a raw call tempting,
  and it skips the shared auth, timeout, and verification the wrapper guarantees. A raw write to
  `api.trello.com` is blocked by the safe-compounds hook, which points back here; a raw read defeats the
  same plumbing even where it isn't blocked. When an operation has no wrapper, `trello_request()` is the
  right entry point - it still routes through the shared session, base URL, and timeout.

  Board configuration - board names, IDs, purposes, per-board lists and labels, template-card notes - and
  the policy for **when and why** to open or advance a card live in the **`trello-outreach`** skill and
  the project's `trello-boards.yaml` registry. This skill is the mechanics layer, plus "Ending a card"
  and "Money cards", policies that apply to every Trello write.

  ---

  ## Scripts

  All scripts are in the `scripts/` directory next to this SKILL.md file.

  ### trello_utils.py

  The shared Trello client library. Import it from your `.tmp/` scripts:

  ```python
  import sys
  sys.stdout.reconfigure(encoding='utf-8')  # required on Windows for Unicode output
  sys.path.insert(0, '<path-to-skill>/scripts')
  from trello_utils import (
      get_trello_session, trello_request,
      get_board_lists, get_board_cards, get_board_labels,
      create_card, update_card, delete_card, retire_card, add_comment, add_attachment,
      create_label, add_label_to_card, remove_label_from_card, get_or_create_list,
      find_card_by_name, create_card_from_template,
  )
  ```

  #### Signatures

  `session` is what `get_trello_session()` returns.
  Arguments are positional in the order shown.

  ```python signatures
  get_trello_session()
  trello_request(method, path, session, params=None, body=None)
  get_board_lists(board_id, session)     # [{'id', 'name', ...}]
  get_board_cards(board_id, session, fields=None)  # open cards; pass fields='all' to get `start`
  get_board_labels(board_id, session)    # [{'id', 'name', 'color'}]
  create_card(list_id, card_data, session)  # card_data keys: 'title', 'description', 'start' (others are ignored; set 'due' with update_card); returns the card
  update_card(card_id, updates, session)    # updates: Trello field names {'name', 'desc', 'idList', 'start', 'due'}
  delete_card(card_id, session)
  retire_card(card_id, reason, session, outcome='Abandoned')
  add_comment(card_id, text, session)
  add_attachment(card_id, file_path, name, session)  # uploads a local file as an attachment called `name`
  create_label(board_id, name, color, session)
  add_label_to_card(card_id, label_id, session)
  remove_label_from_card(card_id, label_id, session)
  get_or_create_list(board_id, list_name, session)  # returns the list id
  find_card_by_name(board_id, name, session)        # the card, or None
  create_card_from_template(list_id, template_card_id, name, session, keep='checklists')
  ```

  Read the board's real list names with `get_board_lists` (or `trello-boards.yaml`) before picking a list id.
  `get_or_create_list` matches the name exactly and creates a new list on a miss.

  Clear a date by passing None: `update_card(card_id, {'start': None}, session)`, and the same for `due`.

  `python <path-to-skill>/scripts/trello_utils.py related --board <id> [--board <id> ...] --name <text> [--desc <text>]` finds the cards on the same item or the same employer or person.
  Pass the item's employer, person, or title as `--name` and any text carrying its links as `--desc`.

  ### update-trello-from-transcript.py

  Batch-update cards based on meeting transcript follow-ups. See the script's docstring for the full
  config JSON format.

  ```bash
  python <path-to-skill>/scripts/update-trello-from-transcript.py config.json
  ```

  ---

  ## Blocked cards

  Creating or editing a card that's blocked on another card finishing: apply the ⛔ Blocked label and add
  a `Blocked-by: <upstream-shortlink>` line to the description, together, in the same operation. The
  startable-task dependency model (push-unblock via `cascade_unblock`, cross-board pull-unblock via
  `sweep_unblock`) lives in `trello_utils.py` - see the module's own docstrings for how a blocked card is
  freed once its blockers finish.

  ---

  ## Ending a card - move it, never archive it

  A card's work ends with a move to a terminal list.

  - **When Russell's part is done** - move the card to **Finished**, clear its Start, and post a dated comment naming his last step.
    His part is done when every step the card holds for Russell or a worker is complete, with nothing left for him to do or decide.
    A milestone short of that leaves the card open.
  - **The Start test: every Start marks a day with a step for Russell or a worker.**
    Before setting a Start, name that day's step: a follow-up Russell will send, a decision he will make, an event he takes part in, a step of the card's own task, or a check on a session the card's work was handed to.
    Looking for another party's reply counts as no step.
    A follow-up counts when Russell will send it: the card's initiative or board, or the drainer's nudge cadence, plans one for this wait.
    A reminder Russell sends to someone who owes a dated step, or a piece of work beyond a reply, counts too, timed by the drainer's nudge cadence.
    A wait whose initiative ends his part at the step he just took, with no follow-up after it, holds none.
    When looking for a reply is all that remains, his part is done and the card moves to Finished, with the comment saying a reply reopens the work.
    That later reply arrives as its own drainer item, which takes the card up again (next bullet).
    The creation guard below sets the one Start exempt from this test, while a session still works the card.
  - **When you take up work on a card sitting in a terminal list** - move it back to an active list first, so the drainer sees it as live work again.
  - **When the work won't finish on this card** - call `retire_card(card_id, reason, session)`.
    It comments the reason on the card, so name where the work went and link to it, then moves the card to **Abandoned**.

  Archiving an unfinished card hides its task.
  The drainer reads only open cards, the board stops showing it, and an archived card counts as a finished blocker, so anything waiting on it gets unblocked.
  `trello_utils` refuses to archive or delete any card outside a terminal list (`TERMINAL_LIST_SUBSTRS` in `trello_utils.py` names them) and raises `ArchiveRefused`.
  The guard sits inside `trello_request`, so a call made directly through `trello_request` is refused too.
  Archiving a card that already sits in a terminal list goes through as usual.

  ---

  ## Money cards

  A card where money is owed or paid wears the `💰 Money` label.
  Add it when you create such a card, and when an existing card turns into one.
  If the board has no label by that exact name, create it with `create_label`, colored `green`.
  A drainer reading the board ranks the card higher for it (the drainer's `trello-queue-model.md`).

  ---

  ## Guarding a new card against the drainer

  The drainer's Trello provider treats any card with no Start date as immediately **startable now** -
  by design, the drainer is "hungry to start." A card created with no Start is therefore eligible for
  pickup on the very next drain cycle, which can race a session that's still actively working the same
  task it just created the card for.

  **Give the card a real Start date at creation, every time** - Start is the date that decides when the drainer may pick a card up,
  the "work-on-it / go-live" day, for outreach follow-ups and task cards alike:

  - **If the true next-touch date is already known** (a stated deadline, a fixed cadence), use it
    directly.
  - **Otherwise - the common case, since a card is usually created before its first outbound message
    even goes out - pad the Start out beyond any plausible single working session.** A week is a safe
    margin: a near-term Start (e.g. "tomorrow") can still get raced if the creating session runs
    long - left open over a weekend, two-plus days can pass with the session still mid-task and the
    card already past its guard date. The padded Start isn't a business date; it exists purely to keep
    the drainer off the card while it's still being worked.

  **Correct the date the moment the sitting actually ends** - the message sends, the task is handed
  off, whatever "done for now" means for this card - to the real next-touch date per the nudge cadence (or to Finished when the Start test finds no step left),
  exactly as CLEAR already does. A padded date left uncorrected is a safe failure (the card just
  surfaces a week later than it ideally would), not a silent drop, but don't rely on that - correct it
  as soon as the guard is no longer needed.

  ---

  ## Start vs Due

  Trello cards carry two distinct native date fields - don't confuse them:

  - **`start`** is the date that decides when the drainer may pick a card up (see the drainer's `trello-provider.md`
    for the full model) - it's the "work-on-it / resurface" day. Every reschedule (a nudge, a hold-back, an
    advance, a Russell-requested date change) means setting `start`.
  - **`due`** is a separate deadline that ranks a card once its Start has arrived: a card with an
    incomplete `due` and a `start` in the past is worked soonest-due first, ahead of ordinary cards.
    It never decides when a card resurfaces, so a card with only `due` set (no `start`) is not ranked
    by it. Set `due` alongside `start` when a card has an external deadline.

  ```python
  update_card(card_id, {'start': '2026-08-28'}, session)  # reschedules when it resurfaces
  update_card(card_id, {'due': '2026-08-28'}, session)     # ranks the card by this deadline once its start has arrived
  ```

  ---

  ## Checklists

  Checklists have no typed wrapper - use `trello_request` directly:

  ```python
  checklist = trello_request('POST', '/checklists', session, body={'idCard': card_id, 'name': 'Actions'})
  trello_request('POST', f'/checklists/{checklist["id"]}/checkItems', session, body={'name': 'Contact identified', 'pos': 'bottom'})
  ```

  ---

  ## Card templates

  Some boards keep **template cards** - real cards flagged `isTemplate: true` that hold a reusable
  description and set of checklists. The template *definition lives on the board itself*, not in code: to
  change the process, edit the template card in Trello. This skill only knows how to *apply* a template.

  Which boards have templates, the template card names, and when to apply each one are board-specific -
  read `trello-boards.yaml`.

  To create a new card from a template, copying its checklists:

  ```python
  tpl = find_card_by_name(board_id, 'TEMPLATE: Sponsorship Renewal', session)
  card = create_card_from_template(list_id, tpl['id'], 'Acme Sponsorship Renewal 2027', session)
  # pass keep='checklists,labels,attachments' to copy more than the checklists
  ```

  Template cards are returned by `get_board_cards` like any other card (flagged `isTemplate`), so filter
  them out when iterating real cards:
  `[c for c in get_board_cards(...) if not c.get('isTemplate')]`.

  A template card still renders as a normal (badged) card in whatever list it lives in - it is **not**
  hidden from the board. To keep templates out of an active funnel, park them in a dedicated list (e.g. a
  "Templates" list). The list they sit in doesn't matter to `find_card_by_name` - it matches by name.

  ---

  ## Verification output

  End every script with a printed summary and exactly one of:
  - `Verification passed ✅`
  - `Verification FAILED - N errors`

  Exit code 0 does not mean success - trust the printed output.

  ---

  ## Verifying mutations (read-after-write)

  Trello's bulk `GET /boards/{id}/cards` endpoint can return STALE `idLabels` (and other card fields) for
  some time after a mutation - observed in practice as recently-added labels not appearing in bulk reads
  even when correctly applied. The per-card endpoint `GET /cards/{id}` is authoritative and returns fresh
  data immediately.

  After any mutation (label add/remove, comment, card move, etc.), verify with a per-card GET - never
  re-fetch bulk board cards to check whether a mutation took effect:

  ```python
  trello_request('POST', f"/cards/{card_id}/idLabels", session, body={'value': label_id})
  for attempt in range(3):
      time.sleep(0.5)
      check = trello_request('GET', f"/cards/{card_id}", session, params={'fields': 'idLabels'})
      if label_id in check.get('idLabels', []):
          break
  ```

  This pattern also doubles as a free retry - Trello mutations occasionally fail silently (no exception
  raised) and a re-POST resolves it.

  ---

  ## Label colors

  `green`, `yellow`, `orange`, `red`, `purple`, `blue`, `sky`, `lime`, `pink`, `black`
---
