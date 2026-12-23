from datetime import UTC, datetime, timedelta
from uuid import uuid4

from app.chat import context
from app.chat.store import Line, Work

NOW = datetime(2026, 12, 23, 13, 5, tzinfo=UTC)


def line(role, text, **ago) -> Line:
    return Line(role, text, NOW - timedelta(**ago))


def test_the_model_knows_when_each_message_was_sent():
    work = Work(
        turn_id=uuid4(),
        user_id=uuid4(),
        user_name="小林",
        timezone="Asia/Shanghai",
        question=Line("user", "那明天呢", NOW),
        earlier=[line("user", "今天冷吗", minutes=9), line("assistant", "挺冷的。", minutes=8)],
        transcript=[],
        steps=[],
        usage=[],
        attempt=1,
        last_event=0,
        already_done=[],
    )
    system, *rest = context.messages(work, ["搜网页"])
    assert "小林" in system["content"] and "搜网页" in system["content"]
    assert [m["content"] for m in rest] == [
        "［2026年12月23日 星期三 20:56］\n今天冷吗",
        "挺冷的。",
        "［2026年12月23日 星期三 21:05］\n那明天呢",
    ]
    # Without tools it says so rather than promise a search.
    assert "还不能上网" in context.messages(work, [])[0]["content"]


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
