"""Bills in the shape WeChat Pay and Alipay give them. Everything in them is made up."""

from io import BytesIO

import pyzipper
from openpyxl import Workbook

ALIPAY = [
    "交易时间",
    "交易分类",
    "交易对方",
    "对方账号",
    "商品说明",
    "收/支",
    "金额",
    "收/付款方式",
    "交易状态",
    "交易订单号",
    "商家订单号",
    "备注",
]
WECHAT = [
    "交易时间",
    "交易类型",
    "交易对方",
    "商品",
    "收/支",
    "金额(元)",
    "支付方式",
    "当前状态",
    "交易单号",
    "商户单号",
    "备注",
]


def wechat(at, payee, amount, way="支出", order="", **more) -> list[str]:
    row = {"type": "商户消费", "item": "/", "status": "支付成功", "shop": "/", "note": "/"} | more
    paid = [way, f"¥{amount}", "零钱", row["status"], order or f"42{at}{payee}", row["shop"]]
    return [at, row["type"], payee, row["item"], *paid, row["note"]]


def alipay(at, payee, amount, way="支出", order="", **more) -> list[str]:
    row = {"type": "餐饮美食", "item": "", "status": "交易成功", "shop": "", "note": ""} | more
    paid = [way, amount, "账户余额", row["status"], (order or f"20{at}{payee}") + "\t", row["shop"]]
    return [at, row["type"], payee, "/", row["item"], *paid, row["note"]]


def alipay_csv(rows, first="2026-11-01", last="2026-11-30") -> bytes:
    lines = [
        "-" * 80,
        "导出信息：",
        "姓名：某某",
        f"起始时间：[{first} 00:00:00]    终止时间：[{last} 23:59:59]",
        "导出交易类型：[全部]",
        "------------支付宝（中国）网络技术有限公司  电子客户回单------------",
        # As they are filled up with spaces, with a comma too many at the end.
        ",".join(f"{name:<16}" for name in ALIPAY) + ",",
        *(",".join(row) + "," for row in rows),
    ]
    return ("\r\n".join(lines) + "\r\n").encode("gbk")


def _wechat(rows, first, last) -> list[list[str]]:
    return [
        ["微信支付账单明细"],
        ["微信昵称：[某某]"],
        [f"起始时间：[{first} 00:00:00] 终止时间：[{last} 00:00:00]"],
        ["导出类型：[全部]"],
        [],
        ["----------------------微信支付账单明细列表--------------------"],
        WECHAT,
        *rows,
    ]


def wechat_csv(rows, first="2026-11-01", last="2026-12-01") -> bytes:
    lines = [",".join(row) for row in _wechat(rows, first, last)]
    return "\n".join(lines).encode("utf-8-sig")


def wechat_xlsx(rows, first="2026-11-01", last="2026-12-01") -> bytes:
    book, out = Workbook(), BytesIO()
    for row in _wechat(rows, first, last):
        book.active.append(row)
    book.save(out)
    return out.getvalue()


def zipped(content: bytes, name="账单.csv", password="123456") -> bytes:
    out = BytesIO()
    how = pyzipper.WZ_AES if password else None
    with pyzipper.AESZipFile(out, "w", pyzipper.ZIP_DEFLATED, encryption=how) as archive:
        if password:
            archive.setpassword(password.encode())
        archive.writestr(name, content)
    return out.getvalue()
