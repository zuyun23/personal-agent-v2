"""What a line of a bill is in the book: spent, paid back, received, or nothing that counts.

The versions of the bills differ, so every rule is a plain table that real files can correct.
Categories are given only where the platform or the shop's name says so; the rest is left open."""

import re
from dataclasses import dataclass, replace
from decimal import Decimal

from app.domains.money.bill_files import App, Row
from app.domains.money.words import likely

# Alipay's 交易分类. Those that say nothing (其他, 生活服务, 商业服务) are not in it.
ALIPAY = {
    "餐饮美食": "餐饮",
    "服饰装扮": "购物",
    "日用百货": "购物",
    "家居家装": "购物",
    "数码电器": "购物",
    "运动户外": "购物",
    "美容美发": "购物",
    "母婴亲子": "购物",
    "宠物": "购物",
    "交通出行": "交通",
    "爱车养车": "交通",
    "住房物业": "住房",
    "酒店旅游": "娱乐",
    "文化休闲": "娱乐",
    "教育培训": "学习",
    "医疗健康": "医疗",
    "充值缴费": "水电通讯",
    "公益捐赠": "人情",
    "亲友代付": "人情",
}
CLOSED = ("交易关闭", "已关闭", "失败", "已撤销", "等待付款", "待付款", "未支付")
# Between the user's own pockets. Part of the type: 转入零钱通-来自工商银行(9876).
OWN = ("零钱充值", "零钱提现", "转入零钱通", "零钱通转出", "账户存取")
# In the type and the item only: 某某慈善基金会 is a payee, and no fund.
FUNDS = ("理财", "余额宝", "基金")
REPAID = ("还款", "信用借还")
GIFTS = ("红包", "分分捐", "亲属卡", "赞赏")
BETWEEN_PEOPLE = ("转账", "红包", "群收款", "二维码收款", "赞赏码", "亲属卡")
# What stands before what was written, and what stands there when nothing was.
BEFORE = re.compile(r"^(收款方备注|付款方备注|转账备注)[:：]\s*")
EMPTY = ("", "/", "二维码收款", "微信转账", "转账", "微信红包", "收钱码收款", "商品")
FEE = re.compile(r"服务费[\s¥￥]*(\d{1,7}(?:\.\d{1,2})?)")


@dataclass(frozen=True, slots=True)
class Meant:
    kind: str
    category: str | None = None
    # Why it does not go into the book by itself. own: from one pocket of the user to another.
    # closed: never paid, or paid back in full, which only the line of the refund tells.
    left_out: str | None = None
    # When it is not the whole line: the fee of a withdrawal.
    cents: int | None = None
    # A person was paid, so that the payee says nothing of what it was for.
    person: bool = False


def is_refund(app: App, row: Row) -> bool:
    if app == "wechat":
        return "退款" in row.type
    return row.type == "退款" or row.item.startswith("退款")


def meant(app: App, row: Row) -> Meant:
    refunded = app == "alipay" and "退款成功" in row.status and not is_refund(app, row)
    if refunded or any(word in row.status for word in CLOSED):
        # Alipay calls these 不计收支. What was it, if it was paid?
        as_paid = replace(row, way="out") if row.way == "neither" else row
        return replace(_meant(app, as_paid), left_out="closed")
    return _meant(app, row)


def _meant(app: App, row: Row) -> Meant:
    own = Meant("moved_in" if row.way == "in" else "moved_out", left_out="own")
    if is_refund(app, row):
        # Alipay calls these 不计收支 too, but the money did come back.
        return own if row.way == "out" else Meant("refund")
    if any(word in row.type for word in OWN) or (app == "alipay" and "提现" in row.item):
        fee = _fee(row)
        return Meant("spent", "其他", cents=fee) if fee else own
    about = f"{row.type} {row.item}"
    if row.way == "neither" or any(word in about for word in FUNDS):
        return own
    if any(word in f"{about} {row.payee}" for word in REPAID):
        return own
    if row.way == "in":
        # What others send may be a gift, a share of a dinner or a loan paid back.
        return Meant("earned" if app == "alipay" and row.type == "收入" else "received")
    if any(word in about for word in GIFTS):
        return Meant("spent", "人情", person=True)
    if any(word in row.type for word in BETWEEN_PEOPLE):
        return Meant("spent", likely(row.item), person=True)
    if app == "alipay" and row.type in ALIPAY:
        return Meant("spent", ALIPAY[row.type])
    return Meant("spent", likely(f"{row.item} {row.payee}"))


def words_of(row: Row) -> str:
    """What the bill says it was for, if it says anything."""
    said = BEFORE.sub("", row.item)
    return "" if said in EMPTY else said


def _fee(row: Row) -> int | None:
    match = FEE.search(row.note)
    fee = int(Decimal(match[1]) * 100) if match else 0
    return fee if 0 < fee <= row.cents else None
