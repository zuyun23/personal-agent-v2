"""What a payment was probably for, from the words of the user or the name of the shop.

Words match anywhere, since Chinese has no spaces between words. When a text points at two
categories, nothing is guessed from it. What the user said of the same shop comes first."""

from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.domains.money.models import Entry, PaymentNotice
from app.kernel.changes import Change

CATEGORIES = (
    "餐饮",
    "交通",
    "购物",
    "住房",
    "水电通讯",
    "医疗",
    "娱乐",
    "学习",
    "人情",
    "其他",
)

# fmt: off
WORDS: dict[str, tuple[str, ...]] = {
    "餐饮": (
        "餐饮", "餐厅", "饭店", "饭馆", "菜馆", "家常菜", "酒家", "食府", "食堂", "快餐", "小吃", "卤味", "炒饭", "米饭",
        "盖饭", "面馆", "拉面", "米线", "米粉", "麻辣烫", "火锅", "烧烤", "串串", "饺子", "包子", "馄饨", "汉堡", "披萨",
        "外卖", "饿了么", "肯德基", "麦当劳", "必胜客", "海底捞", "星巴克", "瑞幸", "喜茶", "奈雪", "蜜雪冰城", "茶百道",
        "古茗", "奶茶", "咖啡", "面包", "烘焙", "蛋糕", "甜品", "水果", "生鲜", "菜市场", "买菜", "盒马", "超市", "便利店",
        "7-eleven", "罗森", "美宜佳", "全家", "starbucks", "kfc", "mcdonald",
    ),
    "交通": (
        "滴滴", "打车", "出租车", "网约车", "哈啰", "青桔", "单车", "骑行", "地铁", "公交", "交通卡", "一卡通", "铁路",
        "12306", "高铁", "火车票", "机票", "航空", "加油", "中石化", "中石油", "停车",
    ),
    "水电通讯": ("话费", "流量", "中国移动", "中国联通", "中国电信", "电费", "国家电网", "国网", "水费", "燃气", "宽带"),
    "医疗": ("药房", "药店", "医院", "诊所", "门诊", "体检", "牙科", "口腔"),
    "购物": (
        "百货", "杂货", "商城", "京东", "淘宝", "天猫", "拼多多", "唯品会", "数码", "服饰", "服装", "鞋店", "优衣库", "宜家",
        "名创优品", "理发", "美发", "美甲",
    ),
    "娱乐": (
        "电影", "影院", "影城", "猫眼", "淘票票", "ktv", "网吧", "游戏", "腾讯视频", "爱奇艺", "优酷", "芒果tv", "哔哩哔哩",
        "bilibili", "网易云音乐", "qq音乐", "视频会员", "健身", "景区", "门票", "酒店", "携程", "旅游",
    ),
    "学习": ("培训", "课程", "教育", "书店", "图书", "学费"),
    "住房": ("房租", "租金", "物业", "自如"),
}
# fmt: on


def likely(text: str | None) -> str | None:
    folded = (text or "").casefold()
    found = {c for c, words in WORDS.items() if any(word in folded for word in words)}
    return found.pop() if len(found) == 1 else None


# Between the user's own accounts, or paying back what counted when it was spent.
MOVED = ("还款", "花呗", "借呗", "白条", "提现", "余额宝", "零钱通", "理财", "零钱充值", "余额充值")


def told_by(session: Session, row: PaymentNotice) -> tuple[str, str | None]:
    """Kind and category, as far as the notice says."""
    if row.kind:  # By the rules for bills.
        return row.kind, row.category
    text = f"{row.words} {row.payee or ''}"
    if any(word in text for word in MOVED):
        return ("moved_out" if row.out else "moved_in"), None
    if not row.out:
        return ("refund" if "退" in row.words else "received"), None
    known = learned(session, row.user_id, row.payee) if row.payee else {}
    return "spent", known.get(row.payee) or likely(row.payee)


def ruled(session: Session, user_id: UUID) -> dict[str, str]:
    """What all that is paid to somebody is for, because the user said so once for all of it."""
    rules = select(Change.subject, Change.before).where(
        Change.user_id == user_id, Change.kind == "money.sorted", Change.undone_at.is_(None)
    )
    found = session.execute(rules.order_by(Change.id))
    return {subject.removeprefix("payee:"): data["category"] for subject, data in found}


def learned(session: Session, user_id: UUID, payee: str | None = None) -> dict[str, str]:
    """What the user said payments to this payee, or to each of them, are for."""
    query = select(Entry.payee, Entry.category).where(
        Entry.user_id == user_id,
        Entry.payee == payee if payee else Entry.payee.is_not(None),
        or_(Entry.text.is_not(None), Entry.chosen),
        Entry.category.is_not(None),
    )
    return {payee: category for payee, category in session.execute(query.order_by(Entry.id))}
