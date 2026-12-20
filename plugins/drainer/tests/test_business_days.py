"""Tests for the business-day calendar (scripts/business_days.py): the holidays, the
business-hours clock, and the day a nudge goes out.

Run directly:
    python plugins/drainer/tests/test_business_days.py
"""
import contextlib
import io
import os
import sys
from datetime import date, datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "skills", "drainer", "scripts"))

import business_days  # noqa: E402

failures = []


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n         got:  {got!r}\n         want: {want!r}")
        failures.append(name)


def local(y, mo, d, h, mi=0):
    """A moment in the machine's local zone, the zone the clock counts business hours in."""
    return datetime(y, mo, d, h, mi).astimezone()


# 2026-10-16 is a Friday.
FRI_9 = local(2026, 10, 16, 9)


# --- the business-hours clock --------------------------------------------------------------------------
print("business-hours clock")
check("Friday 9am to Tuesday 9am is 48 business hours",
      round(business_days.business_hours_between(FRI_9, local(2026, 10, 20, 9)), 3), 48.0)
check("Friday 9am to Monday 9am is only 24 (the weekend doesn't count)",
      round(business_days.business_hours_between(FRI_9, local(2026, 10, 19, 9)), 3), 24.0)
check("a Saturday-to-Sunday span counts nothing",
      business_days.business_hours_between(local(2026, 10, 17, 8), local(2026, 10, 18, 20)), 0.0)
check("Wednesday 9am to Friday 9am is 48",
      round(business_days.business_hours_between(local(2026, 10, 14, 9), FRI_9), 3), 48.0)
check("an end before the start is zero", business_days.business_hours_between(FRI_9, FRI_9 - timedelta(hours=1)), 0.0)

# Thanksgiving 2026 is Thursday Nov 26.
TUE_11PM = local(2026, 11, 24, 23)
check("a message from Tuesday 11pm before Thanksgiving reaches 48 business hours only the next Monday 11pm "
      "(Thursday and Friday don't count)",
      round(business_days.business_hours_between(TUE_11PM, local(2026, 11, 30, 23)), 3), 48.0)
check("on the Saturday after Thanksgiving the Tuesday 11pm message has waited 25 business hours",
      round(business_days.business_hours_between(TUE_11PM, local(2026, 11, 28, 17)), 3), 25.0)
check("2026's holidays, with Independence Day observed on Friday Jul 3 and two weeks off from Monday Dec 21",
      sorted(d.isoformat() for d in business_days.us_holidays(2026)),
      ["2026-01-01", "2026-05-25", "2026-07-03", "2026-07-04", "2026-09-07", "2026-11-26", "2026-11-27",
       "2026-11-28", "2026-11-29"]
      + [f"2026-12-{d}" for d in range(21, 32)] + ["2027-01-01", "2027-01-02", "2027-01-03"])
check("Friday Jul 3, 2026 (Independence Day observed) doesn't count",
      round(business_days.business_hours_between(local(2026, 7, 2, 9), local(2026, 7, 6, 9)), 3), 24.0)
check("a Sunday holiday is observed the Monday after (Jul 5, 2027)",
      business_days.business_hours_between(local(2027, 7, 5, 0), local(2027, 7, 6, 0)), 0.0)
check("the clock runs on both sides of the weeks of Christmas and New Year's, Dec 21, 2026 through Jan 3, 2027",
      round(business_days.business_hours_between(local(2026, 12, 18, 0), local(2027, 1, 5, 0)), 3), 48.0)
check("a Monday Christmas puts the week after it in January (Jan 5, 2024)",
      business_days.business_hours_between(local(2024, 1, 5, 0), local(2024, 1, 6, 0)), 0.0)
check("a Sunday New Year's Day is observed the Monday after the two weeks (Jan 2, 2023)",
      business_days.business_hours_between(local(2023, 1, 2, 0), local(2023, 1, 3, 0)), 0.0)

print("\nthe day a nudge goes out")
FRI_18 = date(2026, 12, 18)  # the last business day before the Christmas break
for name, since, days, business, today, goes_out in [
        ("with no holiday in the wait, it is the plain count", date(2026, 10, 16), 8, False, FRI_18 - timedelta(days=60),
         date(2026, 10, 24)),
        ("a 10-day wait across the break leaves its 14 days out", FRI_18, 10, False, FRI_18, date(2027, 1, 11)),
        ("a shorter wait goes out sooner, so nudges don't all land together", FRI_18, 5, False, FRI_18, date(2027, 1, 6)),
        ("asking again on that day gives the same day", FRI_18, 10, False, date(2027, 1, 11), date(2027, 1, 11)),
        ("three business days leave out weekends and the break", FRI_18, 3, True, FRI_18, date(2027, 1, 6)),
        ("a one-day holiday adds one day", date(2026, 9, 4), 7, False, date(2026, 9, 4), date(2026, 9, 12)),
        ("a wait already over goes out today", date(2026, 12, 1), 7, False, FRI_18, FRI_18),
        ("a wait already over during the break goes out Monday Jan 4", date(2026, 12, 1), 7, False, date(2026, 12, 22),
         date(2027, 1, 4)),
        ("a zero-day wait from a holiday goes out the next business day", date(2026, 11, 28), 0, False, date(2026, 11, 28),
         date(2026, 11, 30)),
        ("Independence Day on a Saturday is a holiday", date(2026, 7, 4), 0, False, date(2026, 7, 4), date(2026, 7, 6)),
        ("Independence Day on a Sunday is a holiday too", date(2027, 7, 4), 0, False, date(2027, 7, 4), date(2027, 7, 6))]:
    check(name, business_days.nudge_day(since, days, business, today=today), goes_out)
for name, since, on, goes_out in [
        ("a chosen working day after the break stands", FRI_18, date(2027, 1, 5), date(2027, 1, 5)),
        ("a chosen ordinary weekend day stands", FRI_18, date(2027, 1, 9), date(2027, 1, 9)),
        ("a chosen day in the break keeps its wait", FRI_18, date(2026, 12, 28), date(2027, 1, 11)),
        ("a chosen day in the break with nothing to count from goes out Monday Jan 4", date(2026, 12, 24),
         date(2026, 12, 24), date(2027, 1, 4))]:
    check(name, business_days.nudge_day(since, on=on, today=FRI_18), goes_out)
for name, named, today, goes_out in [
        ("a day the contact named inside the break is followed up the next day", date(2026, 12, 22), FRI_18,
         date(2026, 12, 23)),
        ("the day after a named Friday skips the weekend, still inside the break", date(2026, 12, 25), FRI_18,
         date(2026, 12, 28)),
        ("asking again on that day gives the same day", date(2026, 12, 22), date(2026, 12, 23), date(2026, 12, 23)),
        ("checked a day late inside the break, it goes out that day", date(2026, 12, 22), date(2026, 12, 24),
         date(2026, 12, 24)),
        ("checked late on a weekend, it goes out Monday", date(2026, 12, 22), date(2026, 12, 26),
         date(2026, 12, 28))]:
    check(name, business_days.nudge_day(named, today=today, contact_named=True), goes_out)


def cli(*argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        business_days.main(list(argv))
    return out.getvalue().strip()


FAR = date.today() + timedelta(days=400)
check("the CLI counts calendar days", cli("nudge-day", FAR.isoformat(), "20"), business_days.nudge_day(FAR, 20).isoformat())
check("the CLI counts business days", cli("nudge-day", FAR.isoformat(), "20", "--business"),
      business_days.nudge_day(FAR, 20, True).isoformat())
check("the CLI takes a chosen date", cli("nudge-day", FAR.isoformat(), "--on", (FAR + timedelta(days=9)).isoformat()),
      business_days.nudge_day(FAR, on=FAR + timedelta(days=9)).isoformat())
check("the CLI takes a date the contact named", cli("nudge-day", FAR.isoformat(), "--contact-named"),
      business_days.nudge_day(FAR, contact_named=True).isoformat())


def rejects(*argv):
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            cli(*argv)
    except SystemExit as e:
        return e.code == 2
    return False


check("the CLI rejects --business without <days>",
      rejects("nudge-day", FAR.isoformat(), "--contact-named", "--business"), True)

print(f"\n{'FAILED: ' + ', '.join(failures) if failures else 'all checks passed'}")
sys.exit(1 if failures else 0)
