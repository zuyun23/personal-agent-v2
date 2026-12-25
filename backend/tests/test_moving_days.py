from datetime import date

import pytest

from app.core.moving_days import told

TODAY = date(2027, 5, 24)  # The 18th of the fourth lunar month.


def names(text: str) -> list[str]:
    return [line.split("：")[0].removeprefix("- ") for line in told(text, TODAY).splitlines()[1:]]


@pytest.mark.parametrize(
    ("text", "days"),
    [
        ("阴历九月十九庙会", ["农历九月十九"]),
        ("我们村腊月十六做年例，提前三天喊我", ["农历腊月十六"]),
        ("农历八月廿二搬家", ["农历八月廿二"]),
        ("正月三十和冬月二十一", ["农历正月三十", "农历冬月廿一"]),
        ("农历7月15提醒我上坟", ["农历七月十五"]),
        ("农历十二月初八熬粥", ["农历腊月初八"]),
        (
            "农历八月十五号，农历8月十六，农历 八月 17",
            ["农历八月十五", "农历八月十六", "农历八月十七"],
        ),
        ("腊月26回家，腊月卅贴对联", ["农历腊月廿六", "农历腊月三十"]),
        # Said in so many words, or by the way of counting; the rest may be either.
        ("六月十二摆酒，六月初十喊我", ["农历六月初十", "六月十二（如果说的是农历）"]),
        ("农历三月十五，信用卡六月二十还", ["农历三月十五", "六月二十（如果说的是农历）"]),
        ("我妈生日农历三月初八，阳历四月十二", ["农历三月初八"]),
        ("公历六月十二，农历五月初八", ["农历五月初八"]),
        ("七月十五提醒我交房租", []),
        ("农历生日怎么算，我是六月十二号生的", []),
        ("八月初去旅游", []),
        ("三月初三个人去爬山", []),
        ("7月15日提醒我", []),
        ("农历闰六月初三", []),
        ("那个小年轻国庆节来", []),
    ],
)
def test_days_in_what_is_said(text: str, days: list[str]) -> None:
    assert names(text) == days


@pytest.mark.parametrize(
    ("text", "today", "before", "after"),
    [
        ("清明那天早上七点提醒我去上坟", "2027-04-02", "2026年4月5日", "2027年4月5日（3天后"),
        ("清明扫墓花了 60", "2027-04-06", "2027年4月5日（1天前，星期一）", "2028年4月4日"),
        ("冬至包饺子", "2027-05-24", "2026年12月22日", "2027年12月22日"),
        ("中秋节前五天买月饼", "2027-05-24", "2026年9月25日", "2027年9月15日"),
        ("除夕那天早点叫我", "2027-02-05", "2026年2月16日", "2027年2月5日（今天，星期五）"),
        ("小年前一天提醒我", "2027-12-01", "2027年1月30日", "2028年1月19日"),
        ("母亲节买花", "2027-05-24", "2027年5月9日", "2028年5月14日"),
        ("父亲节送个剃须刀", "2027-05-24", "2026年6月21日", "2027年6月20日"),
        ("正月初五买的烟花花了300", "2027-02-20", "2027年2月10日（10天前", "2028年1月30日"),
    ],
)  # fmt: skip
def test_when_it_was_and_will_be(text: str, today: str, before: str, after: str) -> None:
    _, line = told(text, date.fromisoformat(today)).splitlines()
    assert f"上一次是{before}" in line and f"下一次是{after}" in line


@pytest.mark.parametrize(
    ("text", "on"),
    [
        ("明年农历五月初五带爸妈去旅游", "2028年的是2028年5月28日"),
        ("后年正月初六摆酒", "2029年的是2029年2月18日"),
        ("2029年八月初八结婚", "2029年的是2029年9月15日"),
        ("去年中秋拍的", "2026年的是2026年9月25日"),
    ],
)
def test_the_year_that_is_named(text: str, on: str) -> None:
    [line] = told(text, TODAY).splitlines()[1:]
    assert on in line and "下一次" not in line
