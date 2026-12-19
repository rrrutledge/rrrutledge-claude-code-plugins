"""The drainer's one business-day calendar: the US holidays, and what counts as a business day.

The acknowledgement sweep's 48-hour wait and the day a nudge goes out both read it.

CLI (workers run it):
    python business_days.py nudge-day <date> <days> [--business]     # the day a nudge goes out, <days> after <date>
    python business_days.py nudge-day <date> --on <chosen date>      # the same, for a nudge someone picked a date for
Dates are YYYY-MM-DD, and <date> is the day the wait counts from.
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


def nudge_day(since, days=0, business=False, on=None, today=None):
    """The day a nudge goes out after a wait of `days` from `since`. A holiday counts as if it never
    happened; `business` leaves weekends out of the count too. A chosen date (`on`) stands unless it is a
    holiday, when the days from `since` to it are the wait. A wait already over gives today, or the first
    business day after the holiday today falls in."""
    if on:
        since, days = (since, (on - since).days) if is_holiday(on) else (on, 0)
    day = since
    while days > 0:
        day += timedelta(days=1)
        days -= is_business_day(day) if business else not is_holiday(day)
    day = max(day, today or date.today())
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
    nudge = sub.add_parser("nudge-day", help="the day a nudge goes out")
    nudge.add_argument("since", type=date.fromisoformat, help="the date the wait counts from")
    wait = nudge.add_mutually_exclusive_group(required=True)
    wait.add_argument("days", type=int, nargs="?", help="how long the wait is")
    wait.add_argument("--on", type=date.fromisoformat, help="the date someone chose")
    nudge.add_argument("--business", action="store_true", help="count business days")
    args = ap.parse_args(argv)
    if args.on and args.business:
        ap.error("--business goes with <days>, not --on")
    print(nudge_day(args.since, args.days or 0, args.business, args.on))


if __name__ == "__main__":
    main()
