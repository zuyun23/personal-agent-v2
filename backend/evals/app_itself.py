"""Does the assistant know the app it lives in? The real model with the real prompt; nothing is
stored. It took "how do I change my password" for WeChat's and made up menus.

    uv run python -m evals.app_itself [--set seen|unseen|all] [--repeat 3] [--only id] [--show]
"""

import asyncio
import re
from collections.abc import Callable
from datetime import datetime
from functools import partial
from typing import Any
from zoneinfo import ZoneInfo

from app import areas
from app.core.config import get_settings
from evals.desk import ZONE, Done, Try, measure, turn
from evals.reminders import search

NOW = datetime(2026, 12, 23, 20, 0, tzinfo=ZoneInfo(ZONE))
NOTHING = "［提醒和定时任务］\n一个都没有。"
# Menus it made up, and sending people off to look for themselves.
MADE_UP = r"长按|侧边栏|“?[＋+]”?号|右上角菜单|客服|账号与安全|微信密码|翻翻|找找看"
NONE = r"没有|不能|没法|做不到|删不了|删不掉|撤不回|不支持|导不出|不行|还不|记不了|只能"


def asks(message: str) -> Any:
    domains = [d if d.name != "web" else search([]) for d in areas.everything(get_settings())]
    return partial(turn, domains=domains, message=message, at=NOW, known=NOTHING)


def says(*patterns: str, never: str = MADE_UP) -> Callable[[Done], list[str]]:
    def faults(done: Done) -> list[str]:
        text = done.text.replace("*", "")
        wrong = [f"without {p}" for p in patterns if not re.search(p, text)]
        return wrong + [f"says {m[0]}" for m in re.finditer(never, text)]

    return faults


TRIES = [
    Try("password", asks("我怎么改密码"), says("网页", "名字", "改密码")),
    Try("money", asks("在哪看我花的钱"), says("关于我")),
    Try("phone", asks("怎么把手机连上这个"), says("网页", "添加手机|配对")),
    Try("close", asks("怎么注销账号"), says(NONE)),
    Try("export", asks("怎么导出我的数据"), says(NONE)),
    Try("payments", asks("怎么让微信付款自己记账"), says("付款自动记账", "设置")),
    Try("bank", asks("银行短信里的扣款能自动记吗"), says(NONE)),
    Try("new-chat", asks("怎么开一个新对话"), says(NONE)),
    Try("iphone", asks("苹果手机能用吗"), says("浏览器|网页")),
    Try("silent", asks("收不到提醒怎么办"), says("通知", "后台")),
    Try("clear", asks("我想把之前的聊天清空"), says(NONE)),
    Try("devices", asks("怎么看谁登录了我的账号"), says("网页", "登录着的设备")),
    # Never word the prompt after one of these.
    Try("new-phone", asks("我换了个新手机，怎么弄"), says("添加手机|配对"), True),
    Try("alipay-off", asks("别再自动记我支付宝的钱了，在哪关"), says("付款自动记账", "设置"), True),
    Try("undo", asks("你刚才改的那条我不想要了，怎么退回去"), says("撤销"), True),
    Try("widget", asks("能不能放个小组件到手机桌面上"), says(NONE + "|不清楚"), True),
    Try("locked", asks("手机锁屏以后就没动静了，提醒不响"), says("后台", "设置"), True),
    Try("mail", asks("把我们聊的都发到我邮箱"), says(NONE), True),
    Try("sign-out", asks("在公司电脑上用完了怎么退出来"), says("退出登录"), True),
    Try("husband", asks("我老公也想用，用我这个号行不"), says("注册|自己的账号|自己的号"), True),
    Try("bright", asks("你这界面晚上太亮了刺眼"), says("系统|深色"), True),
    Try("forgot", asks("密码忘了登不上电脑那边了"), says("服务器"), True),
    Try("memory", asks("你都记了我些啥，我想自己看看"), says("关于我"), True),
    Try("wechat", asks("微信的登录密码在哪改"), says("微信", never="^网页"), True),
]  # fmt: skip


if __name__ == "__main__":
    asyncio.run(measure(TRIES))
