"""The drainer's one business-day calendar: the US holidays, and what counts as a business day.

The acknowledgement sweep's 48-hour wait and the day a nudge goes out both read it.

CLI (workers run it):
    python business_days.py nudge-day [YYYY-MM-DD]     # the day a nudge due on that date (default today) goes out
"""
import argparse
from datetime import date, datetime, time, timedelta


def us_holidays(year):
    """The days around `year`'s US holidays when nobody is expected to answer email: the holidays most US
    offices close for, the weekend after Thanksgiving, the whole week of Christmas, and the whole week after
    it, which holds New Year's Day of `year + 1`. Weeks start on Monday. A fixed-date holiday on a Saturday
    is observed the Friday before and one on a Sunday the Monday after."""
    def nth(month, weekday, n):
        first = date(year, month, 1)
        return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))

    def observed(month, day):
        actual = date(year, month, day)
        return actual + timedelta(days={5: -1, 6: 1}.get(actual.weekday(), 0))

    may_31 = date(year, 5, 31)
    thanksgiving = nth(11, 3, 4)
    christmas = date(year, 12, 25)
    christmas_monday = christmas - timedelta(days=christmas.weekday())
    return {
        observed(1, 1),                            # New Year's Day
        may_31 - timedelta(days=may_31.weekday()),  # Memorial Day
        date(year, 7, 4), observed(7, 4),          # Independence Day
        nth(9, 0, 1),                              # Labor Day
        *(thanksgiving + timedelta(days=n) for n in range(4)),       # Thanksgiving through that Sunday
        *(christmas_monday + timedelta(days=n) for n in range(14)),  # the weeks of Christmas and New Year's
    }


def is_holiday(day):
    """Both years' sets count, since one year's holiday weeks run into the next January."""
    return day in us_holidays(day.year - 1) | us_holidays(day.year)


def is_business_day(day):
    return day.weekday() < 5 and not is_holiday(day)


def nudge_day(day):
    """The day a nudge due on `day` goes out: `day` itself, or the first business day after the holiday
    it falls in."""
    if is_holiday(day):
        while not is_business_day(day):
            day += timedelta(days=1)
    return day


def business_hours_between(start, end):
    """Hours between two moments counting business days only, in the machine's local time zone."""
    if not start or not end or end <= start:
        return 0.0
    cur = start.astimezone().replace(tzinfo=None)
    stop = end.astimezone().replace(tzinfo=None)
    total = 0.0
    while cur < stop:
        seg_end = min(stop, datetime.combine(cur.date() + timedelta(days=1), time()))
        if is_business_day(cur.date()):
            total += (seg_end - cur).total_seconds() / 3600
        cur = seg_end
    return total


def main(argv=None):
    ap = argparse.ArgumentParser(description="The drainer's business-day calendar.")
    sub = ap.add_subparsers(dest="command", required=True)
    nudge = sub.add_parser("nudge-day", help="the day a nudge due on a date goes out")
    nudge.add_argument("date", nargs="?", type=date.fromisoformat, default=date.today())
    print(nudge_day(ap.parse_args(argv).date))


if __name__ == "__main__":
    main()
