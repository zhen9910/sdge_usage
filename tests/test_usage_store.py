from datetime import date, datetime

import pytest

from usage_store import UsageStore


@pytest.fixture
def store(tmp_path):
    return UsageStore(tmp_path / "sub" / "usage.db")


def test_add_readings_is_idempotent(store):
    readings = [(datetime(2026, 12, 1, 0, 0), 0.5), (datetime(2026, 12, 1, 0, 15), -0.25)]
    store.add_readings("12345", readings)
    store.add_readings("12345", readings)
    assert store.readings(date(2026, 12, 1), date(2026, 12, 1)) == readings


def test_readings_range_inclusive(store):
    store.add_readings("12345", [
        (datetime(2026, 12, 1, 12, 0), 1.0),
        (datetime(2026, 12, 2, 12, 0), 2.0),
        (datetime(2026, 12, 3, 23, 45), 3.0),
    ])
    assert store.readings(date(2026, 12, 2), date(2026, 12, 3)) == [
        (datetime(2026, 12, 2, 12, 0), 2.0),
        (datetime(2026, 12, 3, 23, 45), 3.0),
    ]


def test_missing_days(store):
    store.add_readings("12345", [
        (datetime(2026, 12, 1, 0, 0), 1.0),
        (datetime(2026, 12, 1, 23, 45), 1.0),
        (datetime(2026, 12, 2, 0, 0), 1.0),
    ])
    assert store.missing_days(date(2026, 12, 1), date(2026, 12, 3)) == [
        date(2026, 12, 2), date(2026, 12, 3)
    ]


def test_missing_days_empty_range(store):
    assert store.missing_days(date(2026, 12, 3), date(2026, 12, 2)) == []


def test_recently_attempted(store):
    store.record_attempts([date(2026, 12, 18)], datetime(2026, 12, 20, 10, 0))
    assert store.recently_attempted(date(2026, 12, 18), datetime(2026, 12, 20, 15, 59)) is True
    assert store.recently_attempted(date(2026, 12, 18), datetime(2026, 12, 20, 16, 1)) is False
    assert store.recently_attempted(date(2026, 12, 19), datetime(2026, 12, 20, 11, 0)) is False


def test_bill_ends_roundtrip(store):
    d1, d2, d3 = date(2026, 11, 12), date(2026, 12, 11), date(2027, 1, 12)
    store.set_bill_ends([d2, d1])
    assert store.bill_ends() == [d1, d2]
    store.set_bill_ends([d3])
    assert store.bill_ends() == [d3]


def test_meter_and_coverage(store):
    assert store.meter() is None
    assert store.coverage() == (None, None, 0)
    store.add_readings("12345", [(datetime(2026, 12, 1, 1, 0), 1.0), (datetime(2026, 12, 4, 1, 0), 1.0)])
    assert store.meter() == "12345"
    assert store.coverage() == (date(2026, 12, 1), date(2026, 12, 4), 2)


def test_dst_fall_back_duplicate_timestamps_are_summed(store):
    # On fall-back day the 1:00-1:45 AM intervals appear twice in local time.
    store.add_readings("12345", [
        (datetime(2026, 11, 1, 1, 0), 0.5),
        (datetime(2026, 11, 1, 1, 0), 0.25),
        (datetime(2026, 11, 1, 2, 0), 1.0),
    ])
    assert store.readings(date(2026, 11, 1), date(2026, 11, 1)) == [
        (datetime(2026, 11, 1, 1, 0), 0.75),
        (datetime(2026, 11, 1, 2, 0), 1.0),
    ]
    # Re-fetching the same day replaces rather than doubles.
    store.add_readings("12345", [(datetime(2026, 11, 1, 1, 0), 0.5), (datetime(2026, 11, 1, 1, 0), 0.25)])
    assert store.readings(date(2026, 11, 1), date(2026, 11, 1))[0] == (datetime(2026, 11, 1, 1, 0), 0.75)


def test_bill_ends_checked_at(store):
    assert store.bill_ends_checked_at() is None
    store.set_bill_ends([date(2026, 12, 11)], checked_at=datetime(2026, 12, 20, 9, 0))
    assert store.bill_ends_checked_at() == datetime(2026, 12, 20, 9, 0)


def test_store_creates_private_parent_dir(tmp_path):
    UsageStore(tmp_path / "new-home" / "usage.db")
    assert (tmp_path / "new-home").stat().st_mode & 0o777 == 0o700
