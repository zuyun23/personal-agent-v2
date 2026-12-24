import time
import zipfile
from datetime import date, datetime
from io import BytesIO

import pytest

from app.domains.money.bill_files import NeedsPassword, Row, Unreadable, read
from app.domains.money.bill_rules import is_refund, meant, words_of
from app.domains.money.models import CHINA
from tests.bill_samples import alipay, alipay_csv, wechat, wechat_csv, wechat_xlsx, zipped

SHOP = wechat("2026-11-02 08:10:00", "街角便利", "12.50", item="早餐", order="4200000001")
NOVEMBER = (date(2026, 11, 1), date(2026, 11, 30))


def test_a_wechat_bill_reads_the_same_in_each_form():
    # Without the zip, in it, with a password and without one.
    forms = [wechat_csv([SHOP]), wechat_xlsx([SHOP])]
    forms += [zipped(forms[0]), zipped(forms[1], "账单.xlsx"), zipped(forms[0], password="")]
    for form in forms:
        bill = read(form, "123456")
        assert (bill.app, bill.first, bill.last) == ("wechat", *NOVEMBER)
        [row] = bill.rows
        assert row.at == datetime(2026, 11, 2, 8, 10, tzinfo=CHINA)
        assert (row.cents, row.way, row.payee, row.item) == (1250, "out", "街角便利", "早餐")
        assert (row.order, row.shop_order, row.note) == ("4200000001", "", "")


def test_an_alipay_bill_with_notes_at_the_end():
    rows = [
        alipay("2026-11-03 12:30:05", "巷子面馆", "1238.50", order="2026110322001"),
        alipay("2026-11-05 09:00:00", "余额宝", "500.00", "不计收支", type="投资理财"),
    ]
    end = "-----\r\n共2笔记录\r\n".encode("gbk")
    bill = read(alipay_csv(rows) + end)
    assert (bill.app, bill.first, bill.last) == ("alipay", *NOVEMBER)
    assert [(row.cents, row.way) for row in bill.rows] == [(123850, "out"), (50000, "neither")]
    assert bill.rows[0].order == "2026110322001"


def test_amounts_are_read_with_signs_and_commas():
    lines = [wechat("2026-11-02 08:10:00", "家具店", text) for text in ("1,238.50", "7", "0.05")]
    assert [row.cents for row in read(wechat_xlsx(lines)).rows] == [123850, 700, 5]


def test_columns_are_found_by_name_and_the_days_by_the_rows():
    text = "收/支,金额,交易状态,交易时间,交易对方\n支出,3.00,交易成功,2026-11-09 07:00:00,地铁\n"
    bill = read(text.encode())
    assert (bill.app, bill.first, bill.last) == ("alipay", date(2026, 11, 9), date(2026, 11, 9))
    assert bill.rows[0].payee == "地铁" and bill.rows[0].order == ""


@pytest.mark.parametrize(
    ("content", "says"),
    [
        (b"%PDF-1.7 and so on", "用于个人对账"),
        (b"", "没认出"),
        (b"day,amount\n2026-11-01,1.00\n", "没认出"),
        (b"\xff\xfe\x00", "不是账单"),
        (b"PK\x03\x04 cut short", "打不开"),
        (b"x" * 10_000_001, "太大"),
        (zipped(b"hello", "readme.txt"), "没有账单"),
        (alipay_csv([]), "一笔都没有"),
        (wechat_csv([[*SHOP[:5], "12.345", *SHOP[6:]]]), "第 8 行的金额"),
        (wechat_csv([[*SHOP[:4], "也许", *SHOP[5:]]]), "第 8 行的金额或收支"),
        (wechat_csv([SHOP, ["昨天", *SHOP[1:]]]), "第 9 行看不懂"),
        (wechat_csv([SHOP, ["共 1 笔"], SHOP]), "第 9 行看不懂"),
        (wechat_csv([[*SHOP[:8], "4.2E+27", *SHOP[9:]]]), "单号坏了"),
    ],
    # A zip is another one each time, and no name for a test.
    ids=range(13),
)
def test_what_is_no_bill_is_refused_in_words(content, says):
    with pytest.raises(Unreadable, match=says):
        read(content, "123456")


def test_a_password_is_asked_for_and_checked():
    with pytest.raises(NeedsPassword, match="要密码"):
        read(zipped(wechat_csv([SHOP])))
    with pytest.raises(NeedsPassword, match="不对"):
        read(zipped(wechat_csv([SHOP])), "654321")


def row(way="out", **more) -> Row:
    return Row(1, datetime(2026, 11, 2, tzinfo=CHINA), more.pop("cents", 1000), way, **more)


@pytest.mark.parametrize(
    ("app", "line", "kind", "why"),
    [
        # What Alipay says itself comes first, but some of it says nothing.
        ("alipay", row(type="日用百货", payee="全家便利店"), "spent", "购物"),
        ("alipay", row(type="其他", payee="阿强炒饭"), "spent", "餐饮"),
        ("alipay", row(type="生活服务", payee="某家政"), "spent", None),
        ("wechat", row(type="商户消费", payee="老百姓大药房"), "spent", "医疗"),
        ("wechat", row(type="扫二维码付款", payee="巷口修鞋"), "spent", None),
        # Between people.
        ("wechat", row(type="微信红包", payee="小马"), "spent", "人情"),
        ("wechat", row(type="分分捐", payee="某某慈善基金会"), "spent", "人情"),
        ("wechat", row(type="转账", payee="小马"), "spent", None),
        ("wechat", row("in", type="转账", payee="小马"), "received", None),
        ("alipay", row("in", type="转账红包", payee="小马"), "received", None),
        ("alipay", row("in", type="收入", payee="某某公司"), "earned", None),
        # Money of one's own.
        ("alipay", row("neither", type="投资理财", payee="余额宝"), "moved_out", "own"),
        ("wechat", row(type="转入零钱通-来自某银行(9876)"), "moved_out", "own"),
        ("wechat", row("neither", type="信用卡还款"), "moved_out", "own"),
        ("alipay", row(type="信用借还", item="花呗主动还款"), "moved_out", "own"),
        ("wechat", row("neither", type="零钱提现", note="服务费¥0.10"), "spent", "其他"),
        ("wechat", row("neither", type="零钱提现", note="服务费¥0.00"), "moved_out", "own"),
        # Not paid, and paid back.
        ("alipay", row("neither", type="餐饮美食", status="交易关闭"), "spent", "closed"),
        ("wechat", row(type="商户消费", status="支付失败"), "spent", "closed"),
        ("alipay", row(type="日用百货", status="退款成功"), "spent", "closed"),
        ("wechat", row(type="商户消费", status="已全额退款"), "spent", None),
        ("wechat", row("in", type="某平台-退款", status="已全额退款"), "refund", None),
        (
            "alipay",
            row("neither", type="退款", item="退款-午餐", status="退款成功"),
            "refund",
            None,
        ),
        ("alipay", row(type="日用百货", status="等待确认收货"), "spent", "购物"),
    ],
)
def test_what_a_line_means(app, line, kind, why):
    found = meant(app, line)
    # The third is the category, or why it does not count.
    assert found.kind == kind and (found.left_out or found.category) == why
    assert is_refund(app, line) == (kind == "refund")


@pytest.mark.parametrize(
    ("item", "words"),
    [
        ("收款方备注:二维码收款", ""),
        ("转账备注：微信转账", ""),
        ("/", ""),
        ("收款方备注:修鞋跟", "修鞋跟"),
        ("红烧牛肉面", "红烧牛肉面"),
    ],
)
def test_only_words_that_say_something_are_kept(item, words):
    (row,) = read(wechat_csv([wechat("2026-11-02 08:10:00", "老王", "5.00", item=item)])).rows
    assert words_of(row) == words


def test_of_a_withdrawal_only_the_fee_is_spent():
    assert meant("wechat", row("neither", type="零钱提现", note="服务费¥0.10")).cents == 10


def test_a_closed_purchase_keeps_its_category_for_when_it_was_paid_after_all():
    closed = meant("alipay", row("neither", type="服饰装扮", status="交易关闭"))
    assert (closed.kind, closed.category, closed.left_out) == ("spent", "购物", "closed")


def large_xlsx(name):
    """With a part of its own that is long but packs well."""
    out = BytesIO(wechat_xlsx([SHOP]))
    with zipfile.ZipFile(out, "a", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name, b"<x/>" * 20_000_000)
    return out.getvalue()


def damaged_zip():
    content = bytearray(zipped(wechat_csv([SHOP] * 50), password=""))
    content[60:90] = b"\xff" * 30
    return bytes(content)


@pytest.mark.parametrize(
    ("make", "says"),
    [
        (lambda: b"\n" * 9_000_000, "最多 20000 笔"),
        (lambda: b"," * 9_000_000, "没认出"),
        (lambda: large_xlsx("xl/worksheets/sheet9.xml"), "太大"),
        (lambda: large_xlsx("xl/styles2.xml"), "太大"),
        (damaged_zip, "打不开"),
    ],
    ids=["lines", "columns", "cells", "styles", "damaged"],
)
def test_a_file_made_to_do_harm_is_refused_soon(make, says):
    content = make()
    began = time.monotonic()
    with pytest.raises(Unreadable, match=says):
        read(content)
    assert time.monotonic() - began < 3


def test_long_texts_take_no_time():
    head = "起始时间：2026-01-01" * 3000
    note = "服务费" + " " * 90_000 + "¥0.10"
    rows = [wechat("2026-11-02 08:10:00", "某银行", "500.00", "/", type="零钱提现", note=note)]
    content = wechat_csv(rows * 100).decode("utf-8-sig")
    began = time.monotonic()
    sheet = read(f"{head}\n{content}".encode())
    assert len(sheet.rows) == 100 and all(len(row.note) <= 200 for row in sheet.rows)
    assert meant("wechat", sheet.rows[0]).left_out == "own"
    assert time.monotonic() - began < 3
