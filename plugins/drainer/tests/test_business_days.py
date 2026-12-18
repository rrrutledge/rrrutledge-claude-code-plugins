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
for name, due, goes_out in [
        ("an ordinary weekday keeps its day", date(2026, 12, 18), date(2026, 12, 18)),
        ("an ordinary weekend day keeps its day", date(2026, 12, 19), date(2026, 12, 19)),
        ("the first day of the Christmas break waits for Monday Jan 4", date(2026, 12, 21), date(2027, 1, 4)),
        ("so does the last day of it, in the next year", date(2027, 1, 3), date(2027, 1, 4)),
        ("the Saturday after Thanksgiving waits for Monday", date(2026, 11, 28), date(2026, 11, 30)),
        ("Independence Day on a Saturday waits for Monday", date(2026, 7, 4), date(2026, 7, 6)),
        ("Independence Day on a Sunday waits past its observed Monday", date(2027, 7, 4), date(2027, 7, 6)),
        ("a one-day holiday waits for the next day", date(2026, 9, 7), date(2026, 9, 8))]:
    check(name, business_days.nudge_day(due), goes_out)


def cli(*argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        business_days.main(list(argv))
    return out.getvalue().strip()


check("the CLI prints the nudge day", cli("nudge-day", "2026-12-28"), "2027-01-04")
check("with no date it answers for today", cli("nudge-day"), business_days.nudge_day(date.today()).isoformat())

print(f"\n{'FAILED: ' + ', '.join(failures) if failures else 'all checks passed'}")
sys.exit(1 if failures else 0)
