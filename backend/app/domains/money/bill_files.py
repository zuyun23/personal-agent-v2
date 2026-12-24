"""Reads the bills that WeChat Pay and Alipay send by mail: a zip with a password and one CSV or
xlsx in it. A few lines tell of the account and the period, then come the names of the columns,
then a line for each payment, sometimes notes at the end.

Columns are found by name: their order differs between versions. Times are Chinese time. Nothing
here knows the database, and no error repeats what stands in the file."""

import csv
import re
import zipfile
import zlib
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from io import BytesIO, StringIO
from itertools import islice
from typing import Literal

import pyzipper
from openpyxl import load_workbook

from app.domains.money.models import CHINA

MOST_BYTES = 10_000_000
MOST_UNPACKED = 20_000_000
# An xlsx is a zip itself, and its text is much larger than the file.
MOST_IN_XLSX = 60_000_000
# All but the cells is read at once, and takes many times its size.
MOST_BESIDES = 2_000_000
MOST_ROWS = 20_000
# No bill has more columns, or more in a cell. Longer ones would only take time.
WIDE, LONG = 20, 200

App = Literal["wechat", "alipay"]
Way = Literal["in", "out", "neither"]
NAMES: dict[str, str] = {"wechat": "微信", "alipay": "支付宝"}

# What each column is called, in the versions seen.
COLUMNS: dict[App, dict[str, tuple[str, ...]]] = {
    "wechat": {
        "at": ("交易时间",),
        "type": ("交易类型",),
        "payee": ("交易对方",),
        "item": ("商品",),
        "way": ("收/支",),
        "amount": ("金额(元)", "金额（元）", "金额"),
        "status": ("当前状态",),
        "order": ("交易单号",),
        "shop_order": ("商户单号",),
        "note": ("备注",),
    },
    "alipay": {
        "at": ("交易时间", "交易创建时间", "付款时间"),
        "type": ("交易分类",),
        "payee": ("交易对方",),
        "item": ("商品说明", "商品名称"),
        "way": ("收/支",),
        "amount": ("金额", "金额（元）", "金额(元)"),
        "status": ("交易状态",),
        "order": ("交易订单号", "交易号"),
        "shop_order": ("商家订单号", "商户订单号"),
        "note": ("备注",),
    },
}
NEEDED = ("at", "payee", "way", "amount", "status")
WAYS: dict[str, Way] = {
    "收入": "in",
    "支出": "out",
    "不计收支": "neither",
    "/": "neither",
    "": "neither",
}
# What becomes of the number of an order when a spreadsheet stores the file anew.
SPOILT = re.compile(r"\d[Ee]\+\d")
FROM = re.compile(r"起始时间[：:][\s\[]*(\d{4}-\d{2}-\d{2})")
UNTIL = re.compile(r"终止时间[：:][\s\[]*(\d{4}-\d{2}-\d{2})(?:\s+(\d{2}:\d{2}:\d{2}))?")
TIMES = ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M")


class Unreadable(Exception):
    """The file is no bill that can be read. The words are for the user."""


class NeedsPassword(Unreadable):
    """Or another one than was given."""


@dataclass(frozen=True, slots=True)
class Row:
    line: int
    at: datetime
    cents: int
    way: Way
    type: str = ""
    payee: str = ""
    item: str = ""
    status: str = ""
    order: str = ""
    shop_order: str = ""
    note: str = ""


@dataclass(frozen=True, slots=True)
class Sheet:
    """What stands in a bill."""

    app: App
    first: date
    last: date
    rows: list[Row]


def read(content: bytes, password: str = "") -> Sheet:
    if len(content) > MOST_BYTES:
        raise Unreadable("文件太大了，最大 10 MB。可以分几段时间导出")
    if content.startswith(b"%PDF"):
        raise Unreadable("这是 PDF，读不出每一笔。导出时要选“用于个人对账”，不要选“用于证明材料”")
    if content.startswith(b"PK") and not _is_xlsx(content):
        content = _unpacked(content, password)
    return _bill(_xlsx(content) if _is_xlsx(content) else _csv(content))


def _is_xlsx(content: bytes) -> bool:
    if not content.startswith(b"PK"):
        return False
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            return "[Content_Types].xml" in archive.namelist()
    except zipfile.BadZipFile:
        return False


def _unpacked(content: bytes, password: str) -> bytes:
    """The one bill in the zip. The password is used here and kept nowhere."""
    try:
        with pyzipper.AESZipFile(BytesIO(content)) as archive:
            bills = [
                one
                for one in archive.infolist()
                if one.filename.lower().endswith((".csv", ".xlsx"))
                and not one.filename.startswith(("__MACOSX/", "."))
            ]
            if not bills:
                raise Unreadable("压缩包里没有账单（csv 或 xlsx）")
            if len(bills) > 1:
                raise Unreadable("压缩包里有好几份账单，解开以后一份一份导入")
            [one] = bills
            if one.file_size > MOST_UNPACKED:
                raise Unreadable("账单太大了。可以分几段时间导出")
            if one.flag_bits & 1 and not password:
                raise NeedsPassword("这个压缩包要密码")
            archive.setpassword(password.encode())
            with archive.open(one) as file:
                found = file.read(MOST_UNPACKED + 1)
    except RuntimeError:  # What it raises for a wrong password.
        raise NeedsPassword("密码不对") from None
    except (
        zipfile.BadZipFile,
        pyzipper.BadZipFile,
        zlib.error,
        NotImplementedError,
        ValueError,
        EOFError,
    ):
        # With the older kind of encryption one wrong password in 256 gets as far as this.
        raise Unreadable("这个压缩包打不开，可能没有下载完整，或者密码不对") from None
    if len(found) > MOST_UNPACKED:
        raise Unreadable("账单太大了。可以分几段时间导出")
    return found


def _csv(content: bytes) -> list[list[str]]:
    text = _decoded(content)
    if "\x00" in text:
        raise Unreadable("这个文件不是账单")
    try:
        return _table(csv.reader(StringIO(text, newline="")))
    except csv.Error:
        raise Unreadable("这个文件不是账单") from None


def _table(rows: Iterable[Iterable[object]]) -> list[list[str]]:
    table = []
    for cells in rows:
        if len(table) > MOST_ROWS + 100:
            raise Unreadable(f"一份账单最多 {MOST_ROWS} 笔。可以分几段时间导出")
        table.append([_clean(cell) for cell in islice(cells, WIDE)])
    return table


def _decoded(content: bytes) -> str:
    # GB18030 has all of GBK, which Alipay writes, and hardly ever fails: it comes last.
    utf16 = content.startswith((b"\xff\xfe", b"\xfe\xff"))
    for encoding in ("utf-16",) if utf16 else ("utf-8-sig", "gb18030"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise Unreadable("这个文件不是账单")


def _xlsx(content: bytes) -> list[list[str]]:
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            cells = besides = 0
            for one in archive.infolist():
                if one.filename.startswith(("xl/worksheets/", "xl/sharedStrings")):
                    cells += one.file_size
                else:
                    besides += one.file_size
            if cells > MOST_IN_XLSX or besides > MOST_BESIDES:
                raise Unreadable("账单太大了。可以分几段时间导出")
        book = load_workbook(BytesIO(content), read_only=True, data_only=True)
        try:
            return _table(book.worksheets[0].iter_rows(values_only=True, max_col=WIDE))
        finally:
            book.close()
    except Unreadable:
        raise
    except Exception:  # Of many kinds, when the workbook is broken.
        raise Unreadable("这个表格打不开，可能没有下载完整") from None


def _clean(cell: object) -> str:
    if cell is None:
        return ""
    if isinstance(cell, datetime):
        return cell.strftime(TIMES[0])
    if isinstance(cell, float) and cell.is_integer():
        # Beyond this the last digits are lost, which spoils the number of an order.
        return str(int(cell)) if abs(cell) < 2**53 else f"{cell:E}"
    return str(cell)[:LONG].replace("\t", "").strip()


def _header(table: list[list[str]]) -> tuple[int, App, dict[str, int]]:
    for number, row in enumerate(table[:60]):
        names = {cell: place for place, cell in enumerate(row) if cell}
        for app, wanted in COLUMNS.items():
            found = {
                key: next((names[name] for name in called if name in names), None)
                for key, called in wanted.items()
            }
            if all(found[key] is not None for key in NEEDED):
                return number, app, {key: at for key, at in found.items() if at is not None}
    raise Unreadable("没认出这是微信或支付宝的账单。要选从它们导出的那个文件，不要改里面的内容")


def _period(lines: Iterable[list[str]]) -> tuple[date, date] | None:
    text = " ".join(" ".join(row) for row in lines)
    begins, ends = FROM.search(text), UNTIL.search(text)
    if not begins or not ends:
        return None
    try:
        first, last = date.fromisoformat(begins[1]), date.fromisoformat(ends[1])
    except ValueError:
        return None
    if ends[2] == "00:00:00" and last > first:
        last -= timedelta(days=1)  # Up to midnight: that day is not in it.
    return (first, last) if first <= last else None


def _time(text: str) -> datetime | None:
    for form in TIMES:
        try:
            return datetime.strptime(text, form).replace(tzinfo=CHINA)
        except ValueError:
            continue
    return None


def _cents(text: str) -> int | None:
    plain = re.sub(r"[¥￥,\s元]", "", text)
    if not re.fullmatch(r"[+-]?\d{1,9}(\.\d{1,2})?", plain):
        return None
    return int(abs(Decimal(plain)) * 100)


def _bill(table: list[list[str]]) -> Sheet:
    header, app, columns = _header(table)
    rows: list[Row] = []
    notes = None  # Where the notes at the end begin, or an empty line.
    for line, cells in enumerate(table[header + 1 :], header + 2):
        found = {key: cells[at] for key, at in columns.items() if at < len(cells)}
        at = _time(found.get("at", ""))
        if at is None and not found.get("amount"):
            notes = notes or (line if any(cells) else None)
            continue
        if at is None or notes:
            # Not left out quietly: one payment more or less is never noticed.
            raise Unreadable(f"第 {notes or line} 行看不懂，这份账单没有导入")
        cents, way = _cents(found.get("amount", "")), WAYS.get(found.get("way", ""))
        if cents is None or way is None:
            raise Unreadable(f"第 {line} 行的金额或收支看不懂，这份账单没有导入")
        if SPOILT.search(found.get("order", "")):
            raise Unreadable("这份账单用表格软件存过，单号坏了。请用刚导出的那个文件")
        if len(rows) == MOST_ROWS:
            raise Unreadable(f"一份账单最多 {MOST_ROWS} 笔。可以分几段时间导出")
        words = {
            key: "" if (value := found.get(key, "")) == "/" else value
            for key in ("type", "payee", "item", "status", "order", "shop_order", "note")
        }
        rows.append(Row(line, at, cents, way, **words))
    if not rows:
        raise Unreadable("这份账单里一笔都没有")
    days = [row.at.date() for row in rows]
    first, last = _period(table[:header]) or (min(days), max(days))
    return Sheet(app, min(first, *days), max(last, *days), rows)
