from datetime import date

import pytest

from app.core.dates import Yearly, away


@pytest.mark.parametrize(
    ("day", "start", "found"),
    [
        (Yearly(6, 3), date(2026, 12, 23), date(2027, 6, 3)),
        (Yearly(12, 23), date(2026, 12, 23), date(2026, 12, 23)),
        (Yearly(2, 29), date(2027, 1, 1), date(2027, 2, 28)),
        (Yearly(8, 15, lunar=True), date(2026, 12, 23), date(2027, 9, 15)),
        # The last lunar month of a year is in the next solar one, and may have 29 days.
        (Yearly(12, 30, lunar=True), date(2026, 12, 23), date(2027, 2, 5)),
        (Yearly(1, 1, lunar=True), date(2027, 2, 6), date(2027, 2, 6)),
    ],
)
def test_the_next_time(day, start, found):
    assert day.on_or_after(start) == found


def test_as_words():
    assert str(Yearly(6, 3)) == "6月3日"
    assert str(Yearly(12, 21, lunar=True, year=1990)) == "1990年农历腊月廿一"
    assert str(Yearly(1, 10, lunar=True)) == "农历正月初十"
    assert away(date(2026, 12, 25), date(2026, 12, 23)) == "后天，星期五"


def test_days_that_do_not_exist():
    assert not Yearly(2, 30).exists and not Yearly(13, 1).exists and not Yearly(4, 31).exists
    assert Yearly(2, 29).exists and Yearly(2, 30, lunar=True).exists
