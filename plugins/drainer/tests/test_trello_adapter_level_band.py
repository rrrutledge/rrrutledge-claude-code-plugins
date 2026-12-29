"""Test for providers/trello-adapter.py's band ranking (_referral_band, _level_band, and provider_base's
band_rank - the (priority_band, level_band, referral_band) queue-order policy that both
trello-adapter._enumerate and run-poller.py's cross-source needs-you sort read). No network/Trello
credentials required - _priority_band/_referral_band/_level_band and band_rank are pure functions of a
card dict.
Run directly:
    python plugins/drainer/tests/test_trello_adapter_level_band.py
"""
import importlib.util
import os
import sys

try:  # labels under test carry emoji; keep printing them safe on a non-UTF-8 console (Windows cp1252)
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.path.abspath(os.path.join(HERE, ".."))
ADAPTER = os.path.join(PLUGIN_ROOT, "skills", "drainer", "providers", "trello-adapter.py")
SCRIPTS = os.path.join(PLUGIN_ROOT, "skills", "drainer", "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

spec = importlib.util.spec_from_file_location("trello_adapter", ADAPTER)
adapter_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter_mod)

import provider_base  # noqa: E402 - SCRIPTS is on sys.path above; band_rank is the shared queue-order policy

failures = []


def check(name, condition, detail=""):
    status = "PASS" if condition else "FAIL"
    print(f"  {status}: {name}" + (f" - {detail}" if detail and not condition else ""))
    if not condition:
        failures.append(name)


def card(desc="", labels=None):
    return {"desc": desc, "labels": labels or []}


def test_level_band_reads_desc_line():
    print("test: _level_band parses the 'Priority: ... · <level>' desc line")
    Provider = adapter_mod.Provider
    check("Director/VP-level -> 0 (shared neutral level with email/Slack)",
          Provider._level_band(card("Priority: P1 · Developer enablement · Director/VP-level")) == 0)
    check("P1 IC-level -> 0 (interleaves with email by date)",
          Provider._level_band(card("Priority: P1 · Developer enablement · IC-level", [{"name": "🎯 P1"}])) == 0)
    check("P2 IC-level -> -1",
          Provider._level_band(card("Priority: P2 · Internal enablement · IC-level", [{"name": "🎯 P2"}])) == -1)
    check("no priority line -> 0 (non-job-search board)", Provider._level_band(card("just a normal card")) == 0)
    check("empty desc -> 0", Provider._level_band(card(None)) == 0)


def test_referral_band_reads_label():
    print("test: _referral_band reads the Referral label - 1 with, 0 without")
    Provider = adapter_mod.Provider
    check("canonical '🤝 Referral' label -> 1", Provider._referral_band(card(labels=[{"name": "🤝 Referral"}])) == 1)
    check("bare 'Referral' without the emoji prefix -> 0 (only the canonical form counts)",
          Provider._referral_band(card(labels=[{"name": "Referral"}])) == 0)
    check("no referral label -> 0", Provider._referral_band(card(labels=[{"name": "🎯 P1"}])) == 0)
    check("contact name containing 'referral' does NOT trip it -> 0",
          Provider._referral_band(card(labels=[{"name": "Referral from Dana"}])) == 0)
    check("no labels -> 0", Provider._referral_band(card()) == 0)


def test_referral_label_held_out_of_contacts():
    print("test: the Referral label is not misread as a contact name")
    prov = adapter_mod.Provider.__new__(adapter_mod.Provider)
    prov.channels, prov.features, prov.status_labels = set(), set(), {"blocked", "waiting"}
    _, _, contacts, _ = prov._classify_labels(card(labels=[{"name": "🤝 Referral"}, {"name": "Laptop only"},
                                                           {"name": "Dana Whitfield"}]))
    check("Referral held out; a real person stays a contact", contacts == ["Dana Whitfield"], contacts)


# The real queue-order policy under test - the shared band_rank tuple, plus the trailing date key the
# adapter/poller each append. Reads through band_rank so the test can never drift from the live order.
SORT_KEY = lambda it: (*provider_base.band_rank(it), it["_sort_dt"])


def test_sort_key_orders_level_within_band():
    print("test: (priority_band, level_band, referral_band, date) sort puts Director/VP ahead of IC within the same band")
    Provider = adapter_mod.Provider
    # Contoso (P1 Director/VP, older date) must outrank
    # Northwind (P1 IC, newer date) even though Northwind's date alone would sort first.
    p1_band = adapter_mod._PRIORITY_BAND[1]
    contoso = {
        "name": "Contoso", "_priority_band": p1_band, "_referral_band": 0,
        "_level_band": Provider._level_band(card("Priority: P1 · Eng leadership · Director/VP-level")),
        "_sort_dt": "2026-07-22",
    }
    northwind = {
        "name": "Northwind", "_priority_band": p1_band, "_referral_band": 0,
        "_level_band": Provider._level_band(card("Priority: P1 · Platform · IC-level")),
        "_sort_dt": "2026-08-15",
    }
    ranked = sorted([northwind, contoso], key=SORT_KEY, reverse=True)
    check("Director/VP-level card dispatches before a same-band, newer-dated IC-level card",
          ranked[0]["name"] == "Contoso", [it["name"] for it in ranked])


def test_band_rank_is_priority_then_level_then_referral():
    print("test: band_rank returns (priority, level, referral) - the one place the queue order is defined")
    it = {"_priority_band": 5, "_level_band": -1, "_referral_band": 1}
    check("band_rank orders priority, due rank, level, then referral", provider_base.band_rank(it) == (5, 0, -1, 1),
          provider_base.band_rank(it))
    check("missing bands fall back to neutral", provider_base.band_rank({}) ==
          (provider_base.NEUTRAL_PRIORITY_BAND, 0, 0, 0), provider_base.band_rank({}))


def test_money_label():
    print("test: the 💰 Money label puts a card in the top band and is held out of contacts")
    Provider = adapter_mod.Provider
    top = provider_base.TOP_PRIORITY_BAND
    money = [{"name": "💰 Money"}]
    check("a Money card is in the top band", Provider._priority_band(card(labels=money)) == top)
    check("a P3 role that is also Money is lifted",
          Provider._priority_band(card(labels=money + [{"name": "🎯 P3"}])) == top)
    check("a Money card with a Due date stays in the top band",
          Provider._priority_band(card(labels=money), due_dt=object()) == top)
    check("bare 'Money' without the emoji does not count",
          Provider._priority_band(card(labels=[{"name": "Money"}])) == provider_base.NEUTRAL_PRIORITY_BAND)
    prov = adapter_mod.Provider.__new__(adapter_mod.Provider)
    prov.channels, prov.features, prov.status_labels = set(), set(), {"blocked", "waiting"}
    _, _, contacts, _ = prov._classify_labels(card(labels=money + [{"name": "Dana Whitfield"}]))
    check("Money held out; a real person stays a contact", contacts == ["Dana Whitfield"], contacts)


def test_due_band():
    print("test: due band - an incomplete Due on a started card sits between the top band and neutral, soonest Due first")
    from datetime import datetime, timezone, timedelta
    Provider = adapter_mod.Provider
    now = datetime(2026, 11, 17, tzinfo=timezone.utc)
    start = now - timedelta(days=1)
    def due(days, complete=False, has_start=True):
        c = card()
        c["due"] = (now + timedelta(days=days)).isoformat().replace("+00:00", "Z")
        c["dueComplete"] = complete
        return Provider._due_dt(c, start if has_start else None, now)
    check("incomplete Due on a started card counts", due(3) is not None)
    check("an overdue Due counts", due(-30) is not None)
    check("a Due in 6 days counts", due(6) is not None)
    check("a Due in 8 days does not count", due(8) is None)
    naive = card()
    naive["due"] = "2026-11-18"
    check("a Due without an offset reads as UTC", Provider._due_dt(naive, start, now) is not None)
    check("a completed Due does not count", due(3, complete=True) is None)
    check("a card with no Start does not enter the due band", due(3, has_start=False) is None)
    check("no Due field -> None", Provider._due_dt(card(), start, now) is None)
    top, dueb, neutral = (provider_base.TOP_PRIORITY_BAND, provider_base.DUE_PRIORITY_BAND,
                          provider_base.NEUTRAL_PRIORITY_BAND)
    check("bands run top > due > neutral > P2 > P3", top > dueb > neutral > adapter_mod._PRIORITY_BAND[2]
          > adapter_mod._PRIORITY_BAND[3])
    d = due(2)
    p1, p3 = [{"name": "🎯 P1"}], [{"name": "🎯 P3"}]
    check("a due card takes the due band", Provider._priority_band(card(), due_dt=d) == dueb)
    check("a plain P1 or a P3 with a Due moves up into the due band",
          Provider._priority_band(card(labels=p1), due_dt=d) == dueb
          and Provider._priority_band(card(labels=p3), due_dt=d) == dueb)
    check("a Contact card with a Due stays in the top band",
          Provider._priority_band(card(labels=[{"name": "👤 Contact"}]), due_dt=d) == top)
    check("an in-progress card with a Due stays in the top band",
          Provider._priority_band(card(), in_progress=True, due_dt=d) == top)
    check("no Due keeps neutral", Provider._priority_band(card()) == neutral)
    check("due rank is 0 outside the due band", Provider._due_rank(top, d) == 0 and Provider._due_rank(neutral, None) == 0)

    def stamped(name, days, dt="2026-11-01"):
        dd = due(days) if days is not None else None
        band = Provider._priority_band(card(), due_dt=dd)
        return {"name": name, "_priority_band": band, "_due_rank": Provider._due_rank(band, dd),
                "_level_band": 0, "_referral_band": 0, "_sort_dt": dt}
    items = [stamped("due later", 6), stamped("plain", None, "2026-11-16"), stamped("due soon", -2),
             stamped("due mid", 4)]
    ranked = [it["name"] for it in sorted(items, key=SORT_KEY, reverse=True)]
    check("due band soonest first (overdue leads), then neutral", ranked ==
          ["due soon", "due mid", "due later", "plain"], ranked)

    far = stamped("far", 8)
    check("a Due 8 days out is neutral with a zero due rank",
          far["_priority_band"] == neutral and far["_due_rank"] == 0, far)
    p1far = Provider._priority_band(card(labels=p1), due_dt=due(8))
    check("a far-Due job-search card keeps its P-label band, not the due band",
          p1far == adapter_mod._PRIORITY_BAND[1], p1far)


def test_level_leads_referral_within_band():
    print("test: within a fit tier, level outranks referral - a cold leadership role ahead of a referral IC role")
    p1 = adapter_mod._PRIORITY_BAND[1]
    # Russell's stated order within a tier: referral+Director → cold+Director → referral+IC → cold+IC.
    # A leadership role without a referral is worked before an IC role even with one.
    referral_ic = {"name": "referral IC", "_priority_band": p1, "_referral_band": 1, "_level_band": -1,
                   "_sort_dt": "2026-01-01"}
    cold_director = {"name": "cold Director", "_priority_band": p1, "_referral_band": 0, "_level_band": 0,
                     "_sort_dt": "2026-08-01"}
    ranked = sorted([cold_director, referral_ic], key=SORT_KEY, reverse=True)
    check("a cold Director/VP-level role outranks a same-band referral IC-level role",
          ranked[0]["name"] == "cold Director", [it["name"] for it in ranked])

    referral_director = {"name": "referral Director", "_priority_band": p1, "_referral_band": 1,
                         "_level_band": 0, "_sort_dt": "2026-01-01"}
    full = sorted([cold_director, referral_ic, referral_director,
                   {"name": "cold IC", "_priority_band": p1, "_referral_band": 0, "_level_band": -1,
                    "_sort_dt": "2026-08-01"}], key=SORT_KEY, reverse=True)
    check("full within-tier order is referral-Director, cold-Director, referral-IC, cold-IC",
          [it["name"] for it in full] == ["referral Director", "cold Director", "referral IC", "cold IC"],
          [it["name"] for it in full])


def test_priority_band_still_leads_referral_band():
    print("test: a higher priority band still beats a lower band's referral")
    p1 = adapter_mod._PRIORITY_BAND[1]
    p2 = adapter_mod._PRIORITY_BAND[2]
    p1_cold_ic = {"name": "P1 cold IC", "_priority_band": p1, "_referral_band": 0, "_level_band": -1,
                  "_sort_dt": "2026-01-01"}
    p2_referral_director = {"name": "P2 referral Director", "_priority_band": p2, "_referral_band": 1,
                            "_level_band": 0, "_sort_dt": "2026-08-01"}
    ranked = sorted([p2_referral_director, p1_cold_ic], key=SORT_KEY, reverse=True)
    check("P1 cold IC still outranks a P2 referral Director/VP (tier leads referral)",
          ranked[0]["name"] == "P1 cold IC", [it["name"] for it in ranked])


def test_startable_gate_start_is_the_only_date():
    print("test: _startable - only Start counts; a future Start is the sole way to defer a card")
    Provider = adapter_mod.Provider
    from datetime import datetime, timezone, timedelta
    now = datetime(2026, 8, 18, tzinfo=timezone.utc)
    past = now - timedelta(days=30)
    future = now + timedelta(days=6)

    # A future Start defers, full stop - nothing else can pull the card into play early. This is what
    # keeps a card deferred to "next Monday" from surfacing before then (a stale Due never drags a
    # future-Start card in early).
    check("future Start -> deferred (not startable)", Provider._startable(future, now) is False)
    check("past Start -> startable", Provider._startable(past, now) is True)
    check("Start exactly now -> startable", Provider._startable(now, now) is True)
    check("no Start -> startable immediately (hungry to start)",
          Provider._startable(None, now) is True)


def test_rank_date():
    print("test: _rank_dt - an application not in progress ranks by its Posted day, every other card by Start")
    from datetime import datetime, timezone
    Provider = adapter_mod.Provider
    start = datetime(2026, 12, 20, tzinfo=timezone.utc)
    posted = datetime(2026, 11, 10, 12, tzinfo=timezone.utc)
    cid = "65000000abcdefabcdefabcd"

    def rank(desc, start_dt=start, in_progress=False, job_search=True, labels=None):
        c = card(desc, labels)
        c["id"] = cid
        return Provider._rank_dt(c, start_dt, in_progress, job_search)

    desc = "Priority: P1 · x · IC-level\nPosted: 2026-11-10 (41 days ago)\nComp: up to $200K/yr"
    check("Posted day at noon UTC wins over a later Start", rank(desc) == posted, rank(desc))
    check("Posted day wins with no Start", rank(desc, start_dt=None) == posted)
    check("CRLF description still reads", rank(desc.replace("\n", "\r\n")) == posted)
    check("in-progress list ranks by Start", rank(desc, in_progress=True) == start)
    check("Contact card ranks by Start", rank(desc, labels=[{"name": "👤 Contact"}]) == start)
    check("other initiative ranks by Start", rank(desc, job_search=False) == start)
    check("Posted: unknown ranks by Start", rank("Posted: unknown") == start)
    check("an impossible day ranks by Start", rank("Posted: 2026-13-40") == start)
    check("no Posted line, no Start -> creation date", rank("notes", start_dt=None) == Provider._created_dt(cid))


def test_backlog_age_reads_arrival():
    print("test: received_dt reads `arrived` ahead of a ranking date in `received`")
    it = {"arrived": "2026-12-20T00:00:00+00:00", "received": "2026-10-01T12:00:00+00:00"}
    check("arrived wins", provider_base.received_dt(it).month == 12)
    check("no arrived -> received", provider_base.received_dt({"received": it["received"]}).month == 10)


def test_priority_band_still_leads_level_band():
    print("test: a higher priority band still beats a lower band regardless of level")
    Provider = adapter_mod.Provider
    p1_ic = {"name": "P1 IC", "_priority_band": adapter_mod._PRIORITY_BAND[1], "_referral_band": 0,
             "_level_band": -1, "_sort_dt": "2026-01-01"}
    p2_director = {"name": "P2 Director", "_priority_band": adapter_mod._PRIORITY_BAND[2], "_referral_band": 0,
                    "_level_band": 0, "_sort_dt": "2026-08-01"}
    ranked = sorted([p2_director, p1_ic], key=SORT_KEY, reverse=True)
    check("P1 IC still outranks P2 Director/VP", ranked[0]["name"] == "P1 IC", [it["name"] for it in ranked])


def test_priority_band_above_inbox_pins():
    print("test: _priority_band - in-progress, P1 Director-or-above, and P1 $250K+ people-manager cards rank above neutral")
    Provider = adapter_mod.Provider
    above = provider_base.TOP_PRIORITY_BAND
    p1 = [{"name": "🎯 P1"}]
    p2 = [{"name": "🎯 P2"}]
    p3 = [{"name": "🎯 P3"}]
    mgr = "Priority: P1 · Developer enablement · IC-level\nManages people: yes\nComp: up to $260K/yr (posted)"
    check("P1 people manager at $260K -> above neutral",
          Provider._priority_band(card(mgr, p1)) == above)
    check("P3 people manager at $260K -> its P-tier band (the pay pin is P1-only)",
          Provider._priority_band(card(mgr.replace("P1", "P3"), p3)) == adapter_mod._PRIORITY_BAND[3])
    check("exactly $250K reaches the floor",
          Provider._priority_band(card("Priority: P1 · x · IC-level\nManages people: yes\nComp: up to $250K/yr", p1))
          == above)
    check("P1 people manager at $240K -> its P-tier band",
          Provider._priority_band(card("Priority: P1 · x · IC-level\nManages people: yes\nComp: up to $240K/yr", p1))
          == adapter_mod._PRIORITY_BAND[1])
    check("people manager with no posted pay -> its P-tier band (P1 stays neutral)",
          Provider._priority_band(card("Priority: P1 · x · IC-level\nManages people: yes", p1))
          == adapter_mod._PRIORITY_BAND[1])
    check("IC-level at $300K, manages no one -> its P-tier band (pay lifts people managers only)",
          Provider._priority_band(card("Priority: P1 · x · IC-level\nComp: up to $300K/yr", p1))
          == adapter_mod._PRIORITY_BAND[1])
    check("P1 Director/VP-level with no Comp line -> above neutral",
          Provider._priority_band(card("Priority: P1 · x · Director/VP-level", p1)) == above)
    check("P1 Director/VP-level under the floor -> above neutral",
          Provider._priority_band(card("Priority: P1 · x · Director/VP-level\nComp: up to $180K/yr", p1))
          == above)
    check("P2 Director/VP-level -> its P-tier band (the Director pin is P1-only)",
          Provider._priority_band(card("Priority: P2 · x · Director/VP-level\nComp: up to $300K/yr", p2))
          == adapter_mod._PRIORITY_BAND[2])
    check("P3 Director/VP-level -> its P-tier band",
          Provider._priority_band(card("Priority: P3 · x · Director/VP-level", p3)) == adapter_mod._PRIORITY_BAND[3])
    check("a dollar figure outside a Comp: line is ignored",
          Provider._priority_band(card("Priority: P1 · x · IC-level\nManages people: yes\nnotes: $300K budget", p1))
          == adapter_mod._PRIORITY_BAND[1])
    check("Comp: line figures read with commas and K",
          Provider._priority_band(card("Priority: P1 · x · IC-level\nManages people: yes\n"
                                       "Comp: $200,000 - $262,500", p1)) == above)
    check("in-progress P3 IC card -> above neutral",
          Provider._priority_band(card("Priority: P3 · x · IC-level", p3), in_progress=True) == above)
    check("in-progress unlabeled card -> above neutral",
          Provider._priority_band(card("recruiter thread"), in_progress=True) == above)
    check("👤 Contact still above neutral",
          Provider._priority_band(card(labels=[{"name": "👤 Contact"}])) == above)
    check("people manager (IC-level word + Manages people line) -> level 0, interleaves with email",
          Provider._level_band(card("Priority: P1 · x · IC-level\nManages people: yes")) == 0)
    check("P3 IC-level that manages no one -> level -1",
          Provider._level_band(card("Priority: P3 · x · IC-level\nComp: up to $300K/yr (posted)", p3)) == -1)
    check("P1 IC-level that manages no one -> level 0, whatever the pay",
          Provider._level_band(card("Priority: P1 · x · IC-level\nComp: up to $300K/yr (posted)", p1)) == 0)
    check("P3 people manager under the floor -> level 0",
          Provider._level_band(card("Priority: P3 · x · IC-level\nManages people: yes\nComp: up to $240K/yr", p3)) == 0)


def test_registry_parses_in_progress_lists():
    print("test: _parse_registry reads a board's in_progress_lists")
    text = ("boards:\n"
            "  - name: \"Job Search Outreach\"\n"
            "    id: \"abc\"\n"
            "    initiative: job-search\n"
            "    in_progress_lists: [Applied, Applied / Reached Out, \"In Conversation\"]\n"
            "    purpose: >-\n"
            "      text\n"
            "  - name: \"Other\"\n"
            "    id: \"def\"\n")
    boards = adapter_mod.Provider._parse_registry(text)
    check("job search board carries its in-progress lists",
          boards[0].get("in_progress_lists") == ["Applied", "Applied / Reached Out", "In Conversation"], boards)
    check("a board without the field has none", "in_progress_lists" not in boards[1], boards)


def test_pins_apply_only_to_job_search():
    print("test: above-neutral pins and P-label bands apply only to a job-search card")
    Provider = adapter_mod.Provider
    neutral = provider_base.NEUTRAL_PRIORITY_BAND
    top = adapter_mod.TOP_PRIORITY_BAND
    contact = card(labels=[{"name": "👤 Contact"}])
    p1_dir = card("Priority: P1 · x · Director/VP-level", [{"name": "🎯 P1"}])
    p3 = card(labels=[{"name": "🎯 P3"}])
    plain = card()
    check("Contact card, job-search -> top", Provider._priority_band(contact, job_search=True) == top)
    check("Contact card, other board -> neutral", Provider._priority_band(contact, job_search=False) == neutral)
    check("in-progress card, job-search -> top", Provider._priority_band(plain, in_progress=True, job_search=True) == top)
    check("in-progress card, other board -> neutral",
          Provider._priority_band(plain, in_progress=True, job_search=False) == neutral)
    check("P1 Director, job-search -> top", Provider._priority_band(p1_dir, job_search=True) == top)
    check("P1 Director, other board -> neutral", Provider._priority_band(p1_dir, job_search=False) == neutral)
    check("P3 label, job-search -> below neutral", Provider._priority_band(p3, job_search=True) == neutral - 2)
    check("P3 label, other board -> neutral", Provider._priority_band(p3, job_search=False) == neutral)
    check("default keeps the job-search behavior", Provider._priority_band(contact) == top)


if __name__ == "__main__":
    test_pins_apply_only_to_job_search()
    test_priority_band_above_inbox_pins()
    test_registry_parses_in_progress_lists()
    test_level_band_reads_desc_line()
    test_referral_band_reads_label()
    test_referral_label_held_out_of_contacts()
    test_band_rank_is_priority_then_level_then_referral()
    test_money_label()
    test_due_band()
    test_sort_key_orders_level_within_band()
    test_level_leads_referral_within_band()
    test_startable_gate_start_is_the_only_date()
    test_priority_band_still_leads_level_band()
    test_priority_band_still_leads_referral_band()
    test_rank_date()
    test_backlog_age_reads_arrival()
    print()
    if failures:
        print(f"{len(failures)} FAILED: {failures}")
        sys.exit(1)
    print("all tests passed")
