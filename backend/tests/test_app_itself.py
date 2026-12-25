"""What the assistant is told about the app is still there under that name. If one of these fails,
the page was changed: change the words in `chat/prompt.py` or the guide as well."""

import re
from pathlib import Path

import pytest

from app.chat.prompt import PROMPT
from app.domains.money.tools import GUIDE as MONEY

ROOT = Path(__file__).parents[2]
WEB = "\n".join(p.read_text() for p in [ROOT / "web/index.html", *ROOT.glob("web/**/*.js")])
PHONE = "\n".join(p.read_text() for p in ROOT.glob("android/app/src/main/**/*.kt"))


COMMON = ["对话", "提醒", "关于我", "财务", "计划", "身边的人", "全部记忆", "撤销"]
COMMON += ["新建一块", "删掉这一笔", "不用记着这条", "做完了"]


@pytest.mark.parametrize(
    ("words", "told", "pages"),
    [
        *((name, PROMPT, (WEB, PHONE)) for name in COMMON),
        *((name, PROMPT, (WEB,)) for name in ("添加手机", "登录着的设备", "改密码", "退出登录")),
        *((name, PROMPT, (PHONE,)) for name in ("在后台保持连接", "取消配对")),
        ("付款自动记账", MONEY, (PHONE,)),
        ("导入账单", MONEY, (WEB,)),
    ],
)
def test_what_is_told_about_the_app_is_there(words: str, told: str, pages: tuple[str, ...]) -> None:
    assert words in told
    for page in pages:
        # As a whole: “对话” is in many a sentence as well.
        assert re.search(rf"(?:[\"`>]|\n\s*){re.escape(words)}(?:[\"`<]|\s)", page)
