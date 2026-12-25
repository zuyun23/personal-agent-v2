from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

from app.chat import context
from app.chat.store import Line, Work

NOW = datetime(2026, 12, 23, 13, 5, tzinfo=UTC)


def line(role, text, **ago) -> Line:
    return Line(role, text, NOW - timedelta(**ago))


def work_on(question: Line, earlier: list[Line]) -> Work:
    return Work(
        turn_id=uuid4(),
        user_id=uuid4(),
        timezone="Asia/Shanghai",
        question=question,
        earlier=earlier,
        transcript=[],
        steps=[],
        usage=[],
        attempt=1,
        last_event=0,
        already_done=[],
    )


def test_the_model_knows_when_each_message_was_sent():
    earlier = [line("user", "今天冷吗", minutes=9), line("assistant", "挺冷的。", minutes=8)]
    work = work_on(Line("user", "那明天呢", NOW), earlier)
    system, *rest = context.messages(work, ["搜网页"])
    beside = rest.pop(-2)
    assert beside["role"] == "system" and beside["content"].startswith("［日历］")
    assert "搜网页" in system["content"]
    assert [m["content"] for m in rest] == [
        "［2026年12月23日 星期三 20:56］\n今天冷吗",
        "挺冷的。",
        "［2026年12月23日 星期三 21:05］\n那明天呢",
    ]
    # Without tools it says so rather than promise a search.
    assert "还不能上网" in context.messages(work, [])[0]["content"]


def test_a_calendar_of_three_weeks():
    lines = context.calendar(date(2026, 12, 23)).splitlines()
    assert lines[1].startswith("上周：一 12月14日，") and lines[1].endswith("日 12月20日")
    assert lines[2].startswith("这周：一 12月21日，") and lines[3].endswith("日 1月3日")
    assert lines[4] == "今天是2026年12月23日。"
    # On a Sunday the week is not over yet.
    assert "这周：一 12月21日" in context.calendar(date(2026, 12, 27))


def test_days_that_move_are_told_below_the_calendar():
    """Also when the wish comes one message after the day, and not for what the model said."""
    at = datetime(2027, 4, 2, 12, tzinfo=UTC)
    talk = [
        Line("user", "清明去上坟", at - timedelta(minutes=2)),
        Line("assistant", "好的，中秋也去吗？", at - timedelta(minutes=1)),
    ]

    def known(earlier, said):
        work = work_on(Line("user", said, at), earlier)
        return context.messages(work, [], known="［提醒］")[-2]["content"]

    told = known(talk, "提前两天喊我")
    assert "下一次是2027年4月5日" in told and "中秋" not in told
    assert told.index("［日历］") < told.index("清明") < told.index("［提醒］")
    assert "［这些日子是公历哪天］" not in known([], "提前两天喊我")


def test_only_the_end_of_an_earlier_talk_is_kept():
    old = [
        line(r, f"旧{i}{r}" + "长" * 600, hours=30 - i)
        for i in range(9)
        for r in ("user", "assistant")
    ]
    fresh = [line("user", "新问", minutes=5), line("assistant", "新答", minutes=4)]
    kept = context.recent([*old, *fresh], NOW)
    assert [k.text for k in kept[-2:]] == ["新问", "新答"]
    assert len(kept) == context.BEFORE_PAUSE + 2
    assert all(len(k.text) <= context.BEFORE_PAUSE_CHARS + 2 for k in kept[:-2])


def test_a_long_talk_is_cut_at_a_question():
    talk = [
        line(role, str(i) * 1000, minutes=100 - i)
        for i in range(60)
        for role in ("user", "assistant")
    ]
    kept = context.recent(talk, NOW)
    assert kept[0].role == "user" and kept[-1] == talk[-1]
    assert sum(len(k.text) for k in kept) <= context.HISTORY_CHARS
