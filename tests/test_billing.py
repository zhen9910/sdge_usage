from datetime import date

import pytest

from billing import bill_ends_stale, cycle_range, infer_bill_end_dates


def test_infer_same_year():
    assert infer_bill_end_dates(["Oct 13", "Nov 12", "Dec 11"], date(2026, 12, 20)) == [
        date(2026, 10, 13), date(2026, 11, 12), date(2026, 12, 11)
    ]


def test_infer_across_new_year():
    assert infer_bill_end_dates(["Nov 12", "Dec 11", "Jan 12"], date(2027, 1, 20)) == [
        date(2026, 11, 12), date(2026, 12, 11), date(2027, 1, 12)
    ]
    assert infer_bill_end_dates(["Nov 12", "Dec 11"], date(2027, 1, 5)) == [
        date(2026, 11, 12), date(2026, 12, 11)
    ]


def test_infer_bad_label():
    with pytest.raises(ValueError):
        infer_bill_end_dates(["Foo 1"], date(2026, 12, 20))


def test_cycle_current_and_previous():
    ends = [date(2026, 11, 12), date(2026, 12, 11)]
    today = date(2026, 12, 20)
    assert cycle_range(ends, "current", today) == (date(2026, 12, 12), today)
    assert cycle_range(ends, "previous", today) == (date(2026, 11, 13), date(2026, 12, 11))


def test_cycle_previous_needs_two():
    with pytest.raises(ValueError):
        cycle_range([date(2026, 12, 11)], "previous", date(2026, 12, 20))


def test_cycle_current_needs_one():
    with pytest.raises(ValueError):
        cycle_range([], "current", date(2026, 12, 20))


def test_bill_ends_stale():
    from datetime import datetime
    now = datetime(2026, 12, 20, 9)
    assert bill_ends_stale([], date(2026, 12, 20), None, now) is True
    assert bill_ends_stale([date(2026, 12, 11)], date(2027, 1, 14), None, datetime(2027, 1, 14, 9)) is True
    assert bill_ends_stale([date(2026, 12, 11)], date(2026, 12, 20), None, now) is False


def test_infer_leap_day_label():
    assert infer_bill_end_dates(["Jan 30", "Feb 29"], date(2028, 3, 10)) == [
        date(2028, 1, 30), date(2028, 2, 29)
    ]


def test_infer_duplicate_labels_deduplicated():
    labels = ["Oct 13", "Oct 13", "Nov 12", "Nov 12", "Dec 11", "Dec 11"]
    ends = infer_bill_end_dates(labels, date(2026, 12, 20))
    assert ends == [date(2026, 10, 13), date(2026, 11, 12), date(2026, 12, 11)]
    assert cycle_range(ends, "previous", date(2026, 12, 20)) == (date(2026, 11, 13), date(2026, 12, 11))


def test_bill_ends_refresh_after_27_days_at_most_twice_a_day():
    from datetime import datetime
    ends = [date(2026, 11, 12)]
    # Day 30 after the last bill end, never checked -> refresh
    assert bill_ends_stale(ends, date(2026, 12, 12), None, datetime(2026, 12, 12, 9)) is True
    # Checked 2 h ago -> don't hit the portal again
    assert bill_ends_stale(ends, date(2026, 12, 12), datetime(2026, 12, 12, 7), datetime(2026, 12, 12, 9)) is False
    # Checked 13 h ago -> refresh again
    assert bill_ends_stale(ends, date(2026, 12, 12), datetime(2026, 12, 11, 20), datetime(2026, 12, 12, 9)) is True
    # Early in the cycle -> fresh regardless
    assert bill_ends_stale(ends, date(2026, 11, 20), None, datetime(2026, 11, 20, 9)) is False
