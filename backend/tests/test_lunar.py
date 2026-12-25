from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from app.accounts import service as accounts
from app.domains.reminders import service
from app.domains.reminders.lunar import told
from app.kernel.domain import Asking

TODAY = date(2027, 5, 24)  # The 18th of the fourth lunar month.


@pytest.mark.parametrize(
    ("text", "days"),
    [
        ("六月十二摆酒，六月初十喊我去看灶台", ["农历六月十二", "农历六月初十"]),
        ("阴历九月十九庙会", ["农历九月十九"]),
        ("我们村腊月十六做年例，提前三天喊我", ["农历腊月十六"]),
        ("农历八月廿二搬家", ["农历八月廿二"]),
        ("正月三十和冬月二十一", ["农历正月三十", "农历冬月廿一"]),
        ("农历7月15提醒我上坟", ["农历七月十五"]),
        ("农历十二月初八熬粥", ["农历腊月初八"]),
        # Not lunar days, or not sure to be.
        ("七月十五提醒我交房租", []),
        ("农历生日怎么算，我是六月十二号生的", []),
        ("八月初去旅游", []),
        ("7月15日提醒我", []),
        ("农历闰六月初三", []),
    ],
)
def test_lunar_days_in_what_is_said(text: str, days: list[str]) -> None:
    lines = told(text, TODAY).splitlines()[1:]
    assert [line.split("，")[0].removeprefix("- ") for line in lines] == days


def test_the_next_time_is_told() -> None:
    assert told("端午前后，就是农历五月初五", TODAY) == (
        "［这句话里的农历日子］\n- 农历五月初五，下一次是2027年6月9日（16天后，星期三）"
    )
    # Last week it was: the next one is in another year.
    assert "2028年" in told("四月初十那天", TODAY)


def test_only_for_the_words_it_answers(db):
    """The memory and the outreach read the same list, and there is no such message there."""
    at = datetime(2027, 5, 24, 9, tzinfo=ZoneInfo("Asia/Shanghai"))
    with db.begin() as s:
        user = accounts.add_user(s, "小林").id
        said = service.brief(s, Asking(user, "Asia/Shanghai", at, None, "六月初十喊我"))
        assert "农历六月初十，下一次是2027年7月13日" in said
        assert "农历" not in service.brief(s, Asking(user, "Asia/Shanghai", at))
