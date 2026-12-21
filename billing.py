"""Billing-cycle date logic (pure functions, no I/O).

The SDGE Usage page's Month chart labels each bar with its bill-period END
date, without a year ("Nov 12", "Dec 11", ...), oldest first.
"""

import datetime
from datetime import date, timedelta

# A bill period is roughly a month; once this many days have passed since the
# last known bill end, a newer bill has almost certainly closed.
_STALE_AFTER_DAYS = 33


def infer_bill_end_dates(labels: list[str], today: date) -> list[date]:
    """Turn chronological "Mon D" labels into dates, inferring the years.

    The last label is in today's year unless that would put it in the future.
    Walking backwards, the year drops by one whenever the month goes up.
    """
    try:
        # Parse against a leap year so "Feb 29" is accepted.
        parsed = [datetime.datetime.strptime(f"{label.strip()} 2000", "%b %d %Y") for label in labels]
    except ValueError as e:
        raise ValueError(f"Unrecognised bill-period label: {e}") from None

    dates: list[date] = []
    year = today.year
    for i in range(len(parsed) - 1, -1, -1):
        month, day = parsed[i].month, parsed[i].day
        if i == len(parsed) - 1:
            if date(year, month, day) > today:
                year -= 1
        elif month > parsed[i + 1].month:
            year -= 1
        dates.append(date(year, month, day))
    return sorted(dates)


def cycle_range(bill_ends: list[date], which: str, today: date) -> tuple[date, date]:
    """Return (start, end) of the "current" or "previous" billing cycle."""
    if which == "current":
        if not bill_ends:
            raise ValueError("No bill-period dates known yet")
        return bill_ends[-1] + timedelta(days=1), today
    if which == "previous":
        if len(bill_ends) < 2:
            raise ValueError("Need at least two bill-period dates for the previous cycle")
        return bill_ends[-2] + timedelta(days=1), bill_ends[-1]
    raise ValueError(f"Unknown cycle: {which!r}")


def bill_ends_stale(bill_ends: list[date], today: date) -> bool:
    """True when the known bill-end dates may be missing a newer bill."""
    return not bill_ends or today > bill_ends[-1] + timedelta(days=_STALE_AFTER_DAYS)
