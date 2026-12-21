"""Billing-cycle date logic (pure functions, no I/O).

The SDGE Usage page's Month chart labels each bar with its bill-period END
date, without a year ("Nov 12", "Dec 11", ...), oldest first.
"""

from datetime import date, datetime, timedelta

# Bills close every ~27-34 days. From day 27 after the last known bill end a
# newer bill may have closed, so re-read the chart, at most every 12 hours.
_MAYBE_NEW_BILL_AFTER_DAYS = 27
_RECHECK_EVERY = timedelta(hours=12)


def infer_bill_end_dates(labels: list[str], today: date) -> list[date]:
    """Turn chronological "Mon D" labels into dates, inferring the years.

    The last label is in today's year unless that would put it in the future.
    Walking backwards, the year drops by one whenever the month goes up.
    """
    try:
        # Parse against a leap year so "Feb 29" is accepted.
        parsed = [datetime.strptime(f"{label.strip()} 2000", "%b %d %Y") for label in labels]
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
    # Chart markup can repeat each label (e.g. <g class="tick"><text>).
    return sorted(set(dates))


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


def bill_ends_stale(bill_ends: list[date], today: date, checked_at: datetime | None, now: datetime) -> bool:
    """True when the bill-end dates should be re-read from the portal."""
    if not bill_ends:
        return True
    if today <= bill_ends[-1] + timedelta(days=_MAYBE_NEW_BILL_AFTER_DAYS):
        return False
    return checked_at is None or now - checked_at >= _RECHECK_EVERY
