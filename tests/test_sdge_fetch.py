from datetime import date

import pytest

from sdge_fetch import PortalChanged, parse_calendar_header


@pytest.mark.parametrize("text", ["April 2026", "April\n2026", " April 2026 "])
def test_parse_calendar_header_variants(text):
    assert parse_calendar_header(text) == date(2026, 4, 1)


def test_parse_calendar_header_december():
    assert parse_calendar_header(" December 2026 ") == date(2026, 12, 1)


@pytest.mark.parametrize("text", ["", "2026", "Smarch 2026"])
def test_parse_calendar_header_bad(text):
    with pytest.raises(PortalChanged):
        parse_calendar_header(text)
