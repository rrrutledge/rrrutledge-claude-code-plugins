"""The drainer's one business-day calendar: the US holidays, and what counts as a business day.

Every drainer rule that counts business days or needs to know whether a day is a holiday reads it here."""
from datetime import date, datetime, time, timedelta


def us_holidays(year):
    """The days around `year`'s US holidays when nobody is expected to answer email: the holidays most US
    offices close for, plus the whole week of Christmas and the whole week after it, which holds New Year's
    Day of `year + 1`. Weeks start on Monday. A fixed-date holiday on a Saturday is observed the Friday
    before and one on a Sunday the Monday after."""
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
        observed(7, 4),                            # Independence Day
        nth(9, 0, 1),                              # Labor Day
        thanksgiving,
        thanksgiving + timedelta(days=1),
        *(christmas_monday + timedelta(days=n) for n in range(14)),  # the weeks of Christmas and New Year's
    }


def is_business_day(day):
    """A weekday outside `us_holidays`. Both years' sets count, since one year's holiday weeks run into
    the next January."""
    return day.weekday() < 5 and day not in us_holidays(day.year - 1) | us_holidays(day.year)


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
