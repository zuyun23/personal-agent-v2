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


@pytest.mark.parametrize(
    ("words", "told", "pages"),
    [
        *((name, PROMPT, (WEB, PHONE)) for name in ("对话", "提醒", "关于我", "全部记忆", "撤销")),
        *((name, PROMPT, (WEB,)) for name in ("添加手机", "登录着的设备", "改密码", "退出登录")),
        *((name, PROMPT, (PHONE,)) for name in ("在后台保持连接", "取消配对")),
        ("付款自动记账", MONEY, (PHONE,)),
        ("导入账单", MONEY, (WEB,)),
    ],
)
def test_what_is_told_about_the_app_is_there(words: str, told: str, pages: tuple[str, ...]) -> None:
    assert words in told
    for page in pages:
        assert re.search(rf"[\">“]?{re.escape(words)}", page)
