"""trello poller adapter - outreach boards via the `trello` skill's trello_utils.py (Trello REST).

All Trello mechanics live HERE. The prose describing this adapter's behavior - config parsing, the
Start-gated enumerate, the ranking bands, and the `trello-<slug>-<last6>-<start|nodue>` id scheme - is the
companion `trello-provider.md` sibling `trello-queue-model.md`; the worker-facing half (how to act on
one card and CLEAR it) is `trello-provider.md`. This covers locating trello_utils.py, reading the
`providers.trello` board config out of `drainer-local/config.md`, the Start-gated enumerate,
the id scheme, and the captured item shape. The poller (`scripts/run-poller.py`) loads this adapter
dynamically and drives it through the `ProviderBase` interface - it contains no Trello specifics.

Unlike the gmail/slack/outlook adapters (which enumerate a single inbox), Trello drains several boards,
so this adapter takes a `configure(cfg)` pass from the poller to learn the repo. The board list is the
single source of truth shared with the `trello-outreach` skill: `<repo>/trello-boards.yaml` (name + id
per board). The drainer drains EVERY board in that registry. Per-drainer knobs (`skip_lists` /
`label_vocab`) stay in that repo's drainer-local/config.md. If no registry file is present, it falls back to a
legacy `providers.trello.boards` block in drainer-local/config.md.

The **Start date IS the queue** (startable-task model): the native Start date is a card's
"work-on-it / go-live" date, and it decides when a card is startable. enumerate returns cards in active
lists that are startable and NOT wearing a ⛔ Blocked (skip) label. A card is startable once its Start
has arrived, or immediately when it carries no Start; a future Start is the sole per-card way to defer
a card - "not okay to begin until this day" (see _startable). An initiative doc can also hold its cards
on named lists out of the queue (see _hold_lists). Cards rank by date, most recent first (see
_rank_dt). Blocked cards are suppressed until finishing their upstream runs trello_utils.cascade_unblock
(strips ⛔, sets Start=today). Credentials are TRELLO_API_KEY / TRELLO_TOKEN in the environment (read by
trello_utils.get_trello_session).
"""
import inspect
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone

# scripts/ is on sys.path (the poller inserts it); fall back to a relative add when run standalone.
_SCRIPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)
from provider_base import (ProviderBase, ProviderError, slug, NEUTRAL_PRIORITY_BAND, band_rank,  # noqa: E402
                           DUE_PRIORITY_BAND, TOP_PRIORITY_BAND, find_skill_script)
import recurrence  # noqa: E402 - scripts/ is on sys.path above

# A priority label is exactly "P1"/"P2"/"P3" (optionally with a 🎯 prefix), written by the job-board
# poller (personal-ai-pod job-board-poll.js) to rank a role's fit. Anchored so it matches only a card
# whose whole label IS the priority marker - never a contact name that happens to contain "P1".
_PRIORITY_RE = re.compile(r"^\s*(?:🎯\s*)?P([1-3])\s*$")

# A referral label marks a Job Search Outreach card at a company where someone in Russell's network has
# agreed to refer him - the highest predictor of landing an interview, so within a fit tier a
# referral-backed role is worked before an equally-ranked cold one. The label is always written as the
# exact string "🤝 Referral" by personal-ai-pod's apply-referral-labels.js (the sole writer), so this
# matches that one canonical form; anchored so a contact name containing "referral" never trips it.
_REFERRAL_RE = re.compile(r"^\s*🤝 Referral\s*$")

# A card's Due earns the due band only when it falls within this long from now (a past Due always does).
_DUE_WINDOW = timedelta(days=7)

# A money label marks a card where money comes in or goes out. A "💰 Money" card is pinned to
# TOP_PRIORITY_BAND (see _priority_band).
_MONEY_RE = re.compile(r"^\s*💰 Money\s*$")

# A person follow-up card wears the "👤 Contact" label: it tracks the follow-up cadence with one
# network contact (its Start is the next-ping date), as opposed to an application card, which tracks a
# job's own progress and carries a P1/P2/P3 label instead. The two never share a card. Written as the
# exact string "👤 Contact"; anchored so a role/company name containing "contact" never trips it.
_CONTACT_RE = re.compile(r"^\s*👤 Contact\s*$")

# THE priority policy - the one place it is defined; every other site that mentions a band points here.
# It applies only to a job-search card (resolved initiative `job-search`: the card's initiative label,
# else its board's default). Every other card ranks neutral by date alongside email/Slack, apart from a
# 💰 Money card and a card with a Due date. A job-search card maps to a queue band, ranked
# (band, date) descending against every other drained item. Bands are relative to NEUTRAL_PRIORITY_BAND (email/Slack and every unlabeled card):
#   👤 Contact (person follow-up)  → top band        worked ahead of email/Slack and every application
#   card on an in-progress list    → top band        a live application is worked ahead of the inbox
#   P1 Director-or-above role      → top band        with or without posted pay
#   P1 manager, pay >= floor       → top band        the role Russell needs, whatever its title
#   card with an incomplete Due    → due band        started on purpose with a deadline; soonest Due first;
#                                                    only when the Due is within a week (overdue counts), on every board
#   other P1 application card      → neutral         interleaves with that day's email/Slack by date
#   P2/P3 application card         → below neutral   worked once the neutral band is drained
# The top-band pins and the due band live in _priority_band. A P2/P3 Director or well-paid manager keeps its
# P-tier band, so it still waits behind the inbox and every P1 card, whatever its level or pay.
# A P1 (top-fit) application stays AT neutral, interleaved with email/Slack by its rank date;
# P2/P3 drop below. Within a band, a people manager below the pay floor, or with no posted pay, sits at the
# neutral level (see _level_band) and interleaves with email by date, as does every individual-contributor
# P1; a P2/P3 individual contributor waits behind the same tier's Director-or-above roles and people
# managers. A Contact card or an in-progress-list card on a non-job-search board stays neutral.
_PRIORITY_BAND = {
    1: NEUTRAL_PRIORITY_BAND,
    2: NEUTRAL_PRIORITY_BAND - 1,
    3: NEUTRAL_PRIORITY_BAND - 2,
}

# The pay-band floor: a people-manager card (a `Manages people: yes` desc line) whose `Comp:` desc line
# tops out at or above this annual USD figure ranks above neutral when it is a P1. The personal-ai-pod
# job-board poller records both lines, plus the `Director/VP-level` level word, as facts; this adapter
# alone decides what they rank.
_PAY_BAND_FLOOR = 250_000
_DIRECTOR_LEVEL = "Director/VP-level"
_MANAGES_PEOPLE_RE = re.compile(r"^Manages people:\s*yes\b", re.MULTILINE | re.IGNORECASE)
# A `Comp:` desc line's dollar figures: "$260K", "$262,500", "$262.5k".
_COMP_LINE_RE = re.compile(r"^Comp:(.*)$", re.MULTILINE)
_DOLLAR_RE = re.compile(r"\$\s*(\d[\d,]*(?:\.\d+)?)\s*([kK])?")

# A `Posted:` desc line's day, written by the job-board poller: when the role was posted.
_POSTED_RE = re.compile(r"^Posted:\s*(\d{4}-\d{2}-\d{2})\b", re.MULTILINE)

# An initiative doc's front matter: the `---` block that opens `initiatives/<slug>.md`. Its
# `hold_lists: [A, B]` line holds that initiative's cards on those lists out of the queue (see
# _hold_lists).
_FRONT_MATTER_RE = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)


class Provider(ProviderBase):
    name = "trello"
    SNAPSHOT_TTL_S = 600

    def __init__(self):
        self._utils = self._import_trello_utils()
        self._session = None
        # Defaults; overridden by configure(cfg) once the poller hands us the repo + parsed config.
        self.boards = []
        # Stored lowercased; a list is skipped if any token is a substring of its name (case-insensitive),
        # so emoji-prefixed lists like "📋 Templates" still match the plain "Templates" token.
        self.skip_lists = {"abandoned", "finished", "adopted", "templates"}
        # Same substring rule for labels: a card wearing a skip label is suppressed. "⛔ Blocked" cards
        # are hidden until their upstream clears (the push cascade strips the label). status_labels are
        # the superset held out of contact classification (a ⛔/⏳ label is never a contact name).
        self.skip_labels = {"blocked"}
        self.status_labels = {"blocked", "waiting"}
        self.channels = []
        self.features = []
        # Board name → default initiative slug (from a board's `initiative:` field in the registry);
        # applies to every card on that board when no per-card initiative label is present.
        self.board_initiatives = {}
        self.board_accounts = {}
        # Board name → lowercased names of its in-progress lists (a board's `in_progress_lists:` field in
        # the registry); a card on one of them ranks above neutral (see _PRIORITY_BAND).
        self.board_in_progress_lists = {}
        # The config repo; its initiatives/ folder is re-read for hold_lists on every enumerate.
        self.repo = None
        # Resolved lazily on first enumerate; used to skip cards assigned to someone else.
        self._my_member_id = None
        # Board id -> (monotonic fetch time, trello_utils.get_board_snapshot), filled lazily by capture's
        # related-cards lookup.
        self._snapshots = {}

    # --------------------------------------------------------------- locate the trello-outreach helper
    @staticmethod
    def _import_trello_utils():
        """Locate the `trello` plugin's trello_utils.py - same search shape as gmail-adapter's
        `_find_gmail_js`, via the shared `find_skill_script` helper - and import it."""
        path = find_skill_script(__file__, "trello", os.path.join("scripts", "trello_utils.py"))
        if not path:
            raise ProviderError(
                "Could not locate trello-outreach's trello_utils.py for the trello provider.",
                kind="config")
        import importlib.util
        spec = importlib.util.spec_from_file_location("trello_utils", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    @property
    def session(self):
        if self._session is None:
            self._session = self._utils.get_trello_session()
        return self._session

    # --------------------------------------------------------------- config (boards/skip/label vocab)
    def configure(self, cfg):
        """Learn the boards to drain + the drainer knobs from the repo.

        Boards come from the shared registry `<repo>/trello-boards.yaml` (the same file the
        trello-outreach skill reads) - the drainer drains every board in it. `skip_lists` / `label_vocab`
        are drainer-specific and stay in `drainer-local/config.md`'s `providers.trello` block. If the
        registry file is absent, boards fall back to a legacy `boards:` list in that same block.

        Called by the poller after construction; a no-op contract on ProviderBase means gmail/slack
        ignore it.
        """
        repo = cfg.get("repo")
        if not repo:
            return
        self.repo = repo
        # Drainer knobs (skip_lists / label_vocab) - and legacy boards fallback - from drainer-local/config.md.
        block = self._config_block(repo)
        if block:
            skip = self._list_knob(block, "skip_lists")
            if skip:
                self.skip_lists = {s.lower() for s in skip}
            skip_labels = self._list_knob(block, "skip_labels")
            if skip_labels:
                self.skip_labels = {s.lower() for s in skip_labels}
            status_labels = self._list_knob(block, "status_labels")
            if status_labels:
                self.status_labels = {s.lower() for s in status_labels}
            self.channels = self._list_knob(block, "channels")
            self.features = self._list_knob(block, "features")
        # Boards: the shared registry is authoritative; drainer-local/config.md's boards block is the fallback.
        boards = []
        try:
            with open(os.path.join(repo, "trello-boards.yaml"), encoding="utf-8") as f:
                boards = self._parse_registry(f.read())
        except OSError:
            pass
        if not boards and block:
            boards = self._parse_boards(block)
        if boards:
            self.boards = boards
            self.board_initiatives = {
                b["name"]: b["initiative"] for b in boards if b.get("initiative")}
            self.board_accounts = {b["id"]: b["account"] for b in boards if b.get("account")}
            self.board_in_progress_lists = {
                b["name"]: {n.lower() for n in b["in_progress_lists"]}
                for b in boards if b.get("in_progress_lists")}

    def account_for(self, item):
        """The account the card's board names in the registry, else the source's own."""
        return self.board_accounts.get(item.get("boardId")) or self.account

    @staticmethod
    def _parse_registry(text):
        """Parse `<repo>/trello-boards.yaml` - a `boards:` list of board items, each a `- name:` at
        two-space indent with an `id:` field at four-space indent. Anchoring on those exact indents
        keeps the parse robust against deeper nested fields (per-board `purpose`, `template_cards`, …)
        without needing a full YAML library (none ships with the poller's stdlib runtime). The
        optional four-space `initiative:` field is captured as a board's default initiative slug, the optional
        four-space `account:` field as the Claude account its cards' work runs on, and the
        optional four-space inline list `in_progress_lists: [A, B]` as the board's in-progress list names."""
        boards, cur = [], None
        for line in text.splitlines():
            m_name = re.match(r"^  -\s*name\s*:\s*(.+?)\s*$", line)
            m_id = re.match(r"^    id\s*:\s*(.+?)\s*$", line)
            m_init = re.match(r"^    initiative\s*:\s*(.+?)\s*$", line)
            m_account = re.match(r"^    account\s*:\s*(.+?)\s*(?:#.*)?$", line)
            m_prog = re.match(r"^    in_progress_lists\s*:\s*\[(.*)\]\s*$", line)
            if m_prog and cur is not None:
                cur["in_progress_lists"] = [
                    x.strip().strip('"\'') for x in m_prog.group(1).split(",") if x.strip()]
                continue
            if m_name:
                if cur:
                    boards.append(cur)
                cur = {"name": m_name.group(1).strip().strip('"\'')}
            elif m_id and cur is not None and "id" not in cur:
                cur["id"] = m_id.group(1).strip().strip('"\'')
            elif m_init and cur is not None and "initiative" not in cur:
                cur["initiative"] = m_init.group(1).strip().strip('"\'')
            elif m_account and cur is not None:
                cur["account"] = m_account.group(1).strip().strip('"\'')
        if cur:
            boards.append(cur)
        return [b for b in boards if b.get("id")]

    @staticmethod
    def _parse_boards(block):
        """Parse the `boards:` list of `{name, id}` from the trello block."""
        boards, cur = [], None
        in_boards = False
        for line in block.splitlines():
            if re.match(r"^\s*boards\s*:\s*$", line):
                in_boards = True
                continue
            if in_boards:
                # End of the boards list: a less-indented key at the trello level (4 spaces).
                if re.match(r"^    \S", line) and not line.lstrip().startswith("- ") \
                        and not re.match(r"^\s*(name|id)\s*:", line):
                    in_boards = False
                m_name = re.match(r"^\s*-\s*name\s*:\s*(.+?)\s*$", line)
                m_id = re.match(r"^\s*id\s*:\s*(.+?)\s*$", line)
                if m_name:
                    if cur:
                        boards.append(cur)
                    cur = {"name": m_name.group(1).strip().strip('"\'')}
                elif m_id and cur is not None:
                    cur["id"] = m_id.group(1).strip().strip('"\'')
        if cur:
            boards.append(cur)
        return [b for b in boards if b.get("id")]

    # --------------------------------------------------------------- label classification
    def _classify_labels(self, card):
        """Split a card's labels into (channelLabel, features, contacts, initiativeLabel).

        A yellow label is the card's initiative (its name is returned as initiativeLabel and held out
        of contacts, so an initiative label is never mistaken for a contact name). Remaining labels
        classify by the label_vocab as before."""
        labels = card.get("labels", [])
        initiative = next((l.get("name") for l in labels
                           if (l.get("color") or "").lower() == "yellow" and l.get("name")),
                          None)
        # Hold status labels (⛔ Blocked / ⏳ Waiting), priority labels (🎯 P1/P2/P3), the 🤝 Referral
        # and 💰 Money labels, and the 👤 Contact card-type label out of the name pool so none is ever
        # read as a contact - a status label carries dependency state, a priority label carries fit rank,
        # the referral and money labels carry a queue promotion, and 👤 Contact marks the card as a
        # person-follow-up card, none of them a contact's name.
        names = [l.get("name") for l in labels
                 if l.get("name") and l.get("name") != initiative
                 and not any(tok in l.get("name").lower() for tok in self.status_labels)
                 and not _PRIORITY_RE.match(l.get("name"))
                 and not _REFERRAL_RE.match(l.get("name"))
                 and not _MONEY_RE.match(l.get("name"))
                 and not _CONTACT_RE.match(l.get("name"))]
        channel = next((n for n in names if n in self.channels), None)
        feats = [n for n in names if n in self.features]
        contacts = [n for n in names if n not in self.channels and n not in self.features]
        return channel, feats, contacts, initiative

    @staticmethod
    def _due_dt(card, start_dt, now):
        """The card's Due datetime when it counts for the due band, else None: the Due is set and not
        marked complete, the card has a Start (it was started on purpose; the startable gate already
        ensured that Start has arrived), and the Due falls within _DUE_WINDOW of `now` (a past Due
        qualifies, so overdue counts). A Due further out ranks like a card with no Due."""
        if start_dt is None or card.get("dueComplete"):
            return None
        due = Provider._parse_dt(card.get("due"))
        if due is not None and due.tzinfo is None:
            due = due.replace(tzinfo=timezone.utc)
        if due is None or due - now > _DUE_WINDOW:
            return None
        return due

    @staticmethod
    def _due_rank(band, due_dt):
        """The sort value band_rank reads for the due band: the negated Due epoch seconds, so the
        descending sort puts the soonest (or most overdue) Due first; 0 outside the due band."""
        return -due_dt.timestamp() if band == DUE_PRIORITY_BAND else 0

    @staticmethod
    def _priority_band(card, in_progress=False, due_dt=None, job_search=True):
        """Return a card's queue band (see _PRIORITY_BAND), or neutral when it carries no ranking label.
        Job-search scope: the in-progress, 👤 Contact, P1 Director/manager pins and the P1/P2/P3 bands
        apply only when `job_search` is true (the caller resolves the card's initiative); any other card
        ranks neutral, except a 💰 Money card and a card with a due date, which keep their bands.
        Four pins put a card in the top band, ahead of everything below it: a 👤 Contact
        person-follow-up card and a card on one of its board's in-progress lists (`in_progress`,
        resolved by the caller from the card's list), whatever other labels either wears; a 💰 Money
        card; and a P1 Director-or-above role, with or without posted pay, or a P1 people manager whose
        posted pay reaches _PAY_BAND_FLOOR. Below the pins, a card with a due date within a week (`due_dt`,
        see _due_dt) takes the due band, whatever its P-tier. Otherwise the first P1/P2/P3 priority
        label wins; an application card normally wears exactly one."""
        labels = card.get("labels", [])
        if job_search:
            if in_progress:
                return TOP_PRIORITY_BAND
            if Provider._is_p1(card) and (Provider._is_director_level(card)
                                          or Provider._pays_people_manager_floor(card)):
                return TOP_PRIORITY_BAND
        for l in labels:
            name = l.get("name") or ""
            if _MONEY_RE.match(name) or (job_search and _CONTACT_RE.match(name)):
                return TOP_PRIORITY_BAND
        if due_dt is not None:
            return DUE_PRIORITY_BAND
        if not job_search:
            return NEUTRAL_PRIORITY_BAND
        for l in labels:
            m = _PRIORITY_RE.match(l.get("name") or "")
            if m:
                return _PRIORITY_BAND[int(m.group(1))]
        return NEUTRAL_PRIORITY_BAND

    @staticmethod
    def _comp_max(card):
        """Return the highest annual USD figure on a card's `Comp:` desc line, or None when the card has
        no such line or it names no dollar figure."""
        m = _COMP_LINE_RE.search(card.get("desc") or "")
        if not m:
            return None
        figures = []
        for num, k in _DOLLAR_RE.findall(m.group(1)):
            try:
                value = float(num.replace(",", ""))
            except ValueError:
                continue
            figures.append(value * 1000 if k else value)
        return max(figures) if figures else None

    @staticmethod
    def _is_director_level(card):
        """True for a Director-or-above card (its desc level word is `Director/VP-level`)."""
        return _DIRECTOR_LEVEL in (card.get("desc") or "")

    @staticmethod
    def _manages_people(card):
        """True for a card whose desc carries the poller's `Manages people: yes` line, or whose level
        is Director/VP (every Director-or-above manages people)."""
        return bool(_MANAGES_PEOPLE_RE.search(card.get("desc") or "")) or Provider._is_director_level(card)

    @staticmethod
    def _pays_people_manager_floor(card):
        """True for a people-manager card whose `Comp:` line reaches _PAY_BAND_FLOOR."""
        if not Provider._manages_people(card):
            return False
        comp = Provider._comp_max(card)
        return comp is not None and comp >= _PAY_BAND_FLOOR

    @staticmethod
    def _referral_band(card):
        """Return a card's referral rank from its 🤝 Referral label - 1 when a referral is in hand, 0
        otherwise. Referral is the last band in band_rank (below level), so it only breaks ties among
        same-level roles: a referral role ahead of a cold one of the SAME level, but a cold leadership
        role still ahead of a referral IC role (a leadership role without a referral is worked before an
        IC role even with one). Zero is the shared neutral rank email/Slack and every non-referral card
        carry."""
        for l in card.get("labels", []):
            if _REFERRAL_RE.match(l.get("name") or ""):
                return 1
        return 0

    @staticmethod
    def _level_band(card):
        """Return a card's level rank from its 'Priority: ... · <level>' desc line - 0 for
        Director/VP-level, every people-manager card (a `Manages people: yes` line), every P1 card
        (IC-level included), every non-job-search card, and a job-search card job-board-poll hasn't
        scored yet; -1 for a P2/P3 IC-level job-search card that manages no one. Level leads referral in band_rank, so within a fit tier the level decides
        before referral. Zero is the shared neutral level that email/Slack and ordinary Trello cards also
        carry by default, so a people manager interleaves with mail by date within its priority
        band; a P2/P3 IC posting drops below and waits for that neutral level to clear. A P1 people manager
        at the pay floor, or a P1 Director-or-above, is lifted a whole band instead (see _priority_band)."""
        desc = card.get("desc") or ""
        if "IC-level" in desc and not Provider._manages_people(card) and not Provider._is_p1(card):
            return -1
        return 0

    @staticmethod
    def _is_p1(card):
        """True for a card wearing the P1 priority label."""
        for l in card.get("labels", []):
            m = _PRIORITY_RE.match(l.get("name") or "")
            if m and int(m.group(1)) == 1:
                return True
        return False

    def _has_skip_label(self, card):
        """True if the card wears a suppress label (default: ⛔ Blocked) - hidden until it's cleared."""
        for l in card.get("labels", []):
            nm = (l.get("name") or "").lower()
            if nm and any(tok in nm for tok in self.skip_labels):
                return True
        return False

    @staticmethod
    def _is_contact_card(card):
        """True if the card is a 👤 Contact person-follow-up card. A person card lives in the
        Identified intake list throughout its life and advances by its Start-date nudge cadence, not by
        moving list - so telling it apart from a fresh application card sitting in the same list needs
        this label check, not the card's list."""
        return any(_CONTACT_RE.match(l.get("name") or "") for l in card.get("labels", []))

    @staticmethod
    def _parse_dt(value):
        """Parse a Trello date field (an ISO-8601 string) to an aware datetime, or None if absent/bad."""
        if not value:
            return None
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None

    @staticmethod
    def _created_dt(card_id):
        """Decode a card's creation time from its id: a Trello card id is a Mongo ObjectId whose first
        8 hex chars are the creation Unix timestamp. Used as the sort rank for undated cards, so a blank
        ranks by its age."""
        try:
            return datetime.fromtimestamp(int(card_id[:8], 16), timezone.utc)
        except (ValueError, TypeError):
            return None

    @staticmethod
    def _posted_dt(card):
        """The day on a card's `Posted:` desc line at noon UTC (how the poller stores a day with no time),
        or None when there is no such line or it names no real day (`Posted: unknown`)."""
        m = _POSTED_RE.search(card.get("desc") or "")
        return Provider._parse_dt(f"{m.group(1)}T12:00:00+00:00") if m else None

    @staticmethod
    def _rank_dt(card, start_dt, in_progress, job_search):
        """The date a card ranks by within its bands. A job application not yet in progress (a job-search
        card that is neither on an in-progress list nor a 👤 Contact card) ranks by when the role was
        posted, so a snooze or nudge that moves its Start leaves its place alone. Every other card, and an
        application with no posted day, ranks by its Start (on an in-progress or person card, the day a
        step with a person comes due), and an undated card by its creation date."""
        if job_search and not in_progress and not Provider._is_contact_card(card):
            posted = Provider._posted_dt(card)
            if posted:
                return posted
        return start_dt or Provider._created_dt(card["id"])

    @staticmethod
    def _startable(start_dt, now):
        """Whether a card is in play now. Start is the only date that decides this: a card is startable
        when it has no Start (start immediately) or its Start has arrived. A future Start is the sole
        per-card way to defer a card - it means "not okay to begin until this day". No other card field
        holds it back; an initiative hold works per list (see _hold_lists)."""
        return start_dt is None or start_dt <= now

    def _initiative(self, card, board_name):
        """The card's initiative slug: its initiative label's name slugified (→ initiatives/<slug>.md),
        else its board's default initiative (already a slug in the registry), else None."""
        label = self._classify_labels(card)[3]
        return slug(label, 60) if label else self.board_initiatives.get(board_name)

    def _hold_lists(self):
        """Initiative slug -> the lowercased list names its doc holds out of the queue.

        An initiative doc opts in with a front-matter line `hold_lists: [A, B]`: while that line is
        there, enumerate leaves the initiative's cards on those lists out, so no worker ever picks one
        up. Nothing is written to a held card, so deleting the line puts every held card back in the
        queue on the next cycle at its own Start. Read fresh on every enumerate (the keeper loads providers once
        for days, and the config repo is refreshed to merged main every cycle), so the edit that ends a
        hold takes effect without a restart. A missing folder or an unreadable doc holds nothing."""
        held = {}
        if not self.repo:
            return held
        folder = os.path.join(self.repo, "initiatives")
        try:
            names = os.listdir(folder)
        except OSError:
            return held
        for fn in names:
            if not fn.endswith(".md"):
                continue
            try:
                with open(os.path.join(folder, fn), encoding="utf-8-sig") as f:
                    m = _FRONT_MATTER_RE.match(f.read())
            except OSError:
                continue
            lists = self._list_knob(m.group(1), "hold_lists") if m else []
            if lists:
                held[fn[:-3]] = {n.lower() for n in lists}
        return held

    def _startable_cards(self, board, now, my_id, held):
        """Yield `(card, list_name, start_dt)` for every currently-startable card on one board.

        The single source of truth for "in play", so enumerate (which builds full items) and
        still_in_inbox_ids (which needs only the ids, for the reconcile) apply the same base gate and can
        never drift on it: on an active, non-skip list; not wearing a ⛔ Blocked/skip label; not assigned to
        someone else; and startable now (no Start, or a Start that has arrived - a future Start defers).
        Enumerate also passes `held` (from _hold_lists) to leave out cards on a list their initiative
        holds; the reconcile passes none, so a held card still reads as outstanding there (see
        still_in_inbox_ids).
        The board fetches hit the Trello REST API; a bad token or network error raises to the caller."""
        bid = board["id"]
        bname = board.get("name", bid)
        lists = {l["id"]: l["name"] for l in self._utils.get_board_lists(bid, self.session)}
        for card in self._utils.get_board_cards(bid, self.session, fields="all"):
            list_name = lists.get(card.get("idList"))
            # get_board_lists returns only OPEN lists; a card whose list isn't in that map sits on an
            # archived/closed list (still an open card, but off the board) - not active, skip it.
            if not list_name:
                continue
            if any(tok in list_name.lower() for tok in self.skip_lists):
                continue
            # ⛔ Blocked cards are suppressed until their upstream clears (the push cascade removes the
            # label and sets Start = today, so they resurface on a later drain).
            if self._has_skip_label(card):
                continue
            # Skip cards assigned to someone else; unassigned cards are always Russell's.
            assigned = card.get("idMembers") or []
            if assigned and my_id not in assigned:
                continue
            start_dt = self._parse_dt(card.get("start"))
            if not self._startable(start_dt, now):
                continue
            if held and list_name.lower() in held.get(self._initiative(card, bname), ()):
                continue
            yield card, list_name, start_dt

    # --------------------------------------------------------------- the ProviderBase contract
    def maintain(self, dry_run=False):
        if not self.boards:
            return
        try:
            self._unblock(dry_run)
            now = datetime.now(timezone.utc)
            my_id = self._my_id()
            held = self._hold_lists()
            for board in self.boards:
                for card, _list_name, start_dt in self._startable_cards(board, now, my_id, held):
                    self._sweep_recurring(card, start_dt, now, dry_run)
        except Exception as e:
            raise ProviderError(f"trello maintain failed (auth/API?): {e}", kind="auth")

    def _unblock(self, dry_run):
        """Pull-unblock backstop across EVERY board: cascade_unblock only fires when a worker finishes a
        specific card (a push, triggered at that moment, scoped to one board); it never catches a blocker
        finished by hand in the Trello UI, in a session that forgot the call, or living on a different
        board than the card it blocks (a resume-prep task on Personal Follow-Up blocking an application
        card on Job Search Outreach, say). This combined sweep is a no-op when nothing needs freeing, so
        it's safe to run every cycle and guarantees a blocked card resurfaces on its own once its blockers
        are done, regardless of who/how/where they finished."""
        # The trello plugin updates apart from this one, and an installed copy may lack `dry_run`.
        if dry_run and "dry_run" not in inspect.signature(self._utils.sweep_unblock).parameters:
            print("  DRY-RUN - blocked cards not checked: the installed trello plugin can't check them "
                  "without freeing them; update it.")
            return
        flags = {"dry_run": True} if dry_run else {}
        unblocked = self._utils.sweep_unblock([b["id"] for b in self.boards], self.session, **flags)
        if unblocked:
            did = "DRY-RUN - sweep_unblock would free" if dry_run else "sweep_unblock freed"
            print(f"  {did} {len(unblocked)} card(s): {unblocked}")

    def enumerate(self, limit):
        if not self.boards:
            return []
        try:
            return self._enumerate()
        except ProviderError:
            raise  # already typed (kind preserved) - don't re-wrap as auth
        except Exception as e:
            # The board/list/card fetches hit the Trello REST API with TRELLO_API_KEY / TRELLO_TOKEN;
            # a bad/expired token or network error surfaces here. Raise the typed error so the poller
            # isolates trello and records it to provider-health instead of aborting the whole cycle.
            raise ProviderError(f"trello enumerate failed (auth/API?): {e}", kind="auth")

    def _sweep_recurring(self, card, start_dt, now, dry_run=False):
        """Bring a missed `Recurs:` card forward.
        A card whose Start is a full period or more in the past was not completed (finishing an occurrence
        already moves Start), so Start moves to the latest date on its original schedule that is not in the
        future and one dated comment is left on the card. No digest entry, no opt-out. A failure on one
        card is logged and never stops the cycle: a failed Start write keeps the old Start this cycle, a
        failed comment keeps the move. With `dry_run`, the move is only printed."""
        period = recurrence.parse_period(card.get("desc"))
        if period is None or start_dt is None:
            return
        local = lambda d: d.astimezone().date()  # noqa: E731 - the card history reads in local time
        try:
            new_start = recurrence.moved_start(start_dt, period, now)
            if new_start is None:
                return
            if dry_run:
                print(f"  DRY-RUN - recurring sweep would move card {card['id']} from {local(start_dt)} "
                      f"to {local(new_start)}")
                return
            self._utils.trello_request("PUT", f"/cards/{card['id']}", self.session,
                                       body={"start": new_start.isoformat()})
        except Exception as e:
            print(f"  recurring sweep could not move card {card['id']}: {e}")
            return
        try:
            self._utils.add_comment(
                card["id"], f"{local(now)}: occurrence of {local(start_dt)} missed, moved to {local(new_start)}",
                self.session)
        except Exception as e:
            print(f"  recurring sweep moved card {card['id']} but could not comment: {e}")

    def _my_id(self):
        """Return the authenticated member's Trello ID, fetched once and cached."""
        if self._my_member_id is None:
            me = self._utils.trello_request("GET", "/members/me", self.session,
                                            params={"fields": "id"})
            self._my_member_id = me.get("id") if isinstance(me, dict) else None
        return self._my_member_id

    def _enumerate(self):
        now = datetime.now(timezone.utc)
        my_id = self._my_id()
        items = []
        held = self._hold_lists()
        for board in self.boards:
            bname = board.get("name", board["id"])
            # fields="all" (inside _startable_cards) so the newer `start` date comes back; the same gate
            # feeds still_in_inbox_ids, so every card in play here is one reconcile treats as outstanding
            # (reconcile also counts held cards; see still_in_inbox_ids).
            for card, list_name, start_dt in self._startable_cards(board, now, my_id, held):
                # The three band values; band_rank (provider_base) defines the order they sort in.
                in_progress = list_name.lower() in self.board_in_progress_lists.get(bname, ())
                due_dt = self._due_dt(card, start_dt, now)
                channel, feats, contacts, _ = self._classify_labels(card)
                initiative = self._initiative(card, bname)
                # Only a job-search card is lifted or demoted by the priority policy.
                job_search = initiative == "job-search"
                sort_dt = self._rank_dt(card, start_dt, in_progress, job_search)
                priority_band = self._priority_band(card, in_progress, due_dt, job_search)  # see _PRIORITY_BAND
                referral_band = self._referral_band(card) if job_search else 0  # see _referral_band
                level_band = self._level_band(card) if job_search else 0         # see _level_band
                who = ", ".join(contacts) if contacts else bname
                arrived = start_dt or self._created_dt(card["id"])
                items.append({
                    "cardId": card["id"],
                    "boardId": board["id"],
                    "board": bname,
                    "list": list_name,
                    "name": card.get("name", ""),
                    "start": card.get("start"),
                    "url": card.get("shortUrl") or card.get("url"),
                    "desc": card.get("desc", ""),
                    "channelLabel": channel,
                    "features": feats,
                    "contacts": contacts,
                    "initiative": initiative,
                    # Triage payload fields (mirror the inbox adapters):
                    "from": who,
                    "subject": card.get("name", ""),
                    # `received` carries the card's rank date (_rank_dt) for the cross-source ordering.
                    "received": sort_dt.isoformat() if sort_dt else "(no date)",
                    "preview": f"[{bname} / {list_name}] {(card.get('desc') or '').strip()[:200]}",
                    # When the card came into play, which the digest's backlog age reads in place of a
                    # posting day.
                    "arrived": arrived.isoformat() if arrived else None,
                    "_sort_dt": sort_dt,
                    "_priority_band": priority_band,
                    "_due_rank": self._due_rank(priority_band, due_dt),
                    "_referral_band": referral_band,
                    "_level_band": level_band,
                })
        # Ranked by band_rank (priority, level, referral - the queue policy, defined in provider_base)
        # then the rank date (_rank_dt), all descending: most-recent-first breaks ties within a
        # band+level+referral; a card with no derivable date sorts as `now`.
        items.sort(key=lambda it: (*band_rank(it), it["_sort_dt"] or now), reverse=True)
        # Return every eligible card, untruncated: get_board_cards() already fetched all of them
        # regardless, and the poller's cross-source band_rank sort, with the room for new workers
        # (dispatch.py's `needs` list) is what decides how much actually gets
        # dispatched. Truncating
        # here instead would share one board-local budget across only Trello's own boards: once the OTHER
        # boards' neutral-band cards alone outnumbered it, every P2/P3 job-search card (ranked below
        # neutral - see _PRIORITY_BAND) would be cut before the poller's real throttle ever saw it,
        # regardless of how much room there actually was.
        return items

    def triage_text(self, item):
        """The whole description, for a mode's check (opening.py): triage never runs on this source."""
        return f"[{item['board']} / {item['list']}] {item['desc']}"

    def conversation_key(self, item):
        """Every card is its own conversation, keyed on the card id. A card resurfaces as a new item each
        time its Start moves (see stable_id), so one that comes back while its worker is still open goes
        to that worker, so one card keeps one worker."""
        return f"{self.name}|{item['cardId']}"

    def stable_id(self, item):
        # The Start is PART OF the identity, not just a field: a card recurs every cycle (a nudge bumps
        # its Start out, CLEAR bumps it out), and seen-state keeps a recorded id in seen.json forever while
        # dedup is pure key-presence. So a stable per-card id
        # would be marked seen on the first drain and never resurface when the next Start arrives. Folding
        # the Start in makes each go-live a distinct item that surfaces anew; an undated card stamps to the
        # fixed sentinel `nodue`, so it stays seen until it's given a Start.
        #
        # The stamp carries the time-of-day (YYYYMMDDHHMM, minute precision), so a deliberate same-day
        # reschedule - bumping a card's Start from morning to afternoon - mints a fresh id and dispatches
        # again that same day. Truncating at the minute drops the seconds/ms Trello writes into Start, so
        # an unchanged card mints the identical id on every repeat drain (idempotent), and a card left at
        # its default creation time keeps one id per calendar day.
        stamp_src = item.get("start") or ""
        stamp = "".join(c for c in stamp_src if c.isdigit())[:12] or "nodue"
        return f"{self.name}-{slug(item.get('name'), 40)}-{item['cardId'][-6:]}-{stamp}".strip("-")[:72]

    def still_in_inbox_ids(self):
        """The stable_ids of every currently-startable card across all drained boards - Trello's answer
        to the reconcile's "is this seen item still outstanding at the source?".

        Trello has no inbox, but it has an equivalent: a seen id that STILL names a startable card is one
        whose worker never ran CLEAR (a crashed or closed worker session). CLEAR bumps a card's Start, and the Start
        is part of the stable_id, so a properly cleared card mints a NEW id and its old id is absent from
        this set - reconcile then leaves it alone, exactly as it leaves an archived email alone. The set
        is computed fresh from the boards, so a card CLEAR deferred into the future (its new Start not yet
        arrived) is correctly excluded, and it applies the same base gate as enumerate (via
        _startable_cards), without the initiative hold (below),
        so a blocked / skip-listed / reassigned card is never re-queued.

        A card on a list its initiative holds stays in this set. The reconcile writes every seen id
        missing from the set to a permanent handled memo, so a held card left out here would never
        re-dispatch once its hold lifts. Counting it as outstanding is safe: a re-queue only drops its
        seen key, and enumerate holds it again until the hold lifts.

        Returns None on any board-fetch failure so reconcile SKIPS Trello that cycle: an empty set would
        read as "every Trello card is gone" and re-queue all of them - the failure mode the email path
        guards against the same way. `capture` writes each item's messageId = its stable_id, so the
        reconcile's existing messageId-in-inbox check works over this set unchanged."""
        if not self.boards:
            return None
        try:
            now = datetime.now(timezone.utc)
            my_id = self._my_id()
            ids = set()
            for board in self.boards:
                for card, _list_name, _start_dt in self._startable_cards(board, now, my_id, {}):
                    ids.add(self.stable_id({"name": card.get("name", ""),
                                            "cardId": card["id"], "start": card.get("start")}))
            return ids
        except Exception as e:
            print(f"  trello: still_in_inbox check FAILED ({e}); reconcile skips trello this cycle.")
            return None

    def finished_since(self, records):
        """A captured card that is now archived, or sits on an archived list or one of the trello
        skill's terminal lists, mapped to its last-activity time. That card is done whoever moved it
        there. A card whose fetch fails is left out, so a Trello outage never closes a worker."""
        out, cards = {}, {}
        for iid, rec in records.items():
            cid = rec.get("cardId")
            if not cid:
                continue
            try:
                if cid not in cards:  # each recurrence of a card is its own item on the same card
                    cards[cid] = self._utils.trello_request(
                        "GET", f"/cards/{cid}", self.session,
                        params={"fields": "closed,dateLastActivity", "list": "true",
                                "list_fields": "name,closed"})
            except Exception as e:
                print(f"  trello: finished check for card {cid} FAILED ({e}); its worker stays open.")
                continue
            card = cards[cid]
            lst = card.get("list") or {}
            terminal = card.get("closed") or lst.get("closed") or self._utils._is_terminal_list(lst.get("name"))
            when = self._parse_dt(card.get("dateLastActivity"))
            if terminal and when:
                out[iid] = when
        return out

    def capture(self, item, iid, runtime_dir):
        items_dir = os.path.join(runtime_dir, "items")
        os.makedirs(items_dir, exist_ok=True)
        body_file = os.path.join(items_dir, f"{iid}.trello.md")
        comments = self._fetch_comments(item["cardId"])
        related = self._related_cards(item)
        with open(body_file, "w", encoding="utf-8") as f:
            f.write(f"# {item.get('name')}\n\n"
                    f"Board: {item.get('board')} / List: {item.get('list')}\n"
                    f"Start (work-on-it date): {item.get('start') or '(startable now)'}\n"
                    f"Channel: {item.get('channelLabel') or '(none)'}\n"
                    f"Contacts: {', '.join(item.get('contacts') or []) or '(none)'}\n"
                    f"Initiative: {item.get('initiative') or '(none)'}\n"
                    f"Link: {item.get('url')}\nCardId: {item['cardId']}\n\n"
                    f"## Description\n\n{item.get('desc') or '(empty)'}\n\n## Comments\n\n{comments}\n\n"
                    f"## Related cards on this board\n\n{related}\n")
        record = {
            "id": iid, "source": self.name, "triage": item.get("_bucket", "needs-you"),
            # messageId == the stable_id: it is the handle the reconcile checks against
            # still_in_inbox_ids() (the set of startable-card ids). A cleared card's Start bump mints a
            # new id, so this old one drops out of that set and reconcile leaves it alone; a crashed
            # worker's card keeps this id, stays in the set, and is re-queued.
            "messageId": iid,
            "kind": item.get("_kind"), "triageReason": item.get("_triageReason"),
            "correspondent": item.get("_correspondent"),
            "cardId": item["cardId"], "board": item.get("board"),
            "list": item.get("list"), "name": item.get("name"),
            "start": item.get("start"),
            "url": item.get("url"), "contacts": item.get("contacts") or [],
            "channelLabel": item.get("channelLabel"), "initiative": item.get("initiative"),
            "bodyFile": body_file,
            "ts": datetime.now(timezone.utc).isoformat(),
        }
        json_file = os.path.join(items_dir, f"{iid}.json")
        with open(json_file, "w", encoding="utf-8") as f:
            json.dump(record, f, indent=2)
        return json_file

    def _related_cards(self, item):
        """The capture's "Related cards on this board" section: other cards on the board, archived and
        Abandoned/Finished included, that are the same item or open with the same employer or person
        (trello_utils.find_related_cards). A failed lookup says so, so the worker searches by hand."""
        if not hasattr(self._utils, "get_board_snapshot"):
            return "(not looked up: the installed trello plugin predates the related-cards lookup; update it)"
        try:
            # An item queued before captures carried boardId names its board only by name.
            bid = item.get("boardId") or next(b["id"] for b in self.boards if b.get("name") == item.get("board"))
            # Cards captured from one board within a few minutes share one board-wide fetch; the keeper
            # process lives for days, so an older snapshot is refetched.
            fetched, snapshot = self._snapshots.get(bid, (0, None))
            if time.monotonic() - fetched > self.SNAPSHOT_TTL_S:
                snapshot = self._utils.get_board_snapshot(bid, self.session)
                self._snapshots[bid] = (time.monotonic(), snapshot)
            same, head = self._utils.find_related_cards(
                {"id": item["cardId"], "name": item.get("name"), "desc": item.get("desc")}, snapshot)
        except Exception as e:
            return f"(lookup failed: {e})"

        def line(c):
            where = f"{c['list']}, archived" if c["closed"] else c["list"]
            state = "decided" if c["decided"] else "open"
            age = "older" if c["older"] else "newer"
            return f"- [{c['name']}]({c['url']}) - {where} - {state}, {age} than this card - {c['why']}"

        def block(title, cards):
            # Open cards first, then newest, so a capped list keeps the cards a decision turns on.
            cards = sorted(cards, key=lambda c: (c["decided"], c["older"]))
            rows = [f"{title} ({len(cards)}):"] + ([line(c) for c in cards[:10]] or ["- none"])
            return rows + ([f"- ...and {len(cards) - 10} more"] if len(cards) > 10 else [])

        return "\n".join(block("Same item (same name ignoring punctuation, or a shared posting id)", same)
                         + [""] + block("Same employer or person", head))

    def _fetch_comments(self, card_id):
        try:
            actions = self._utils.trello_request(
                "GET", f"/cards/{card_id}/actions", self.session,
                params={"filter": "commentCard", "limit": "50"})
        except Exception:
            return "(could not load comments)"
        if not actions:
            return "(none)"
        out = []
        for a in actions:
            who = (a.get("memberCreator") or {}).get("fullName", "?")
            when = a.get("date", "")
            text = (a.get("data") or {}).get("text", "")
            out.append(f"- {when} {who}: {text}")
        return "\n".join(out)
