"""Looking things up on the public web."""

import re
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, Field, field_validator

from app.core.config import Settings
from app.kernel.domain import Asking, Domain, Link, Result, Tool

PAGES = 6
TITLE, TEXT = 100, 320
SECONDS = 15
# Addresses, phone numbers and long numbers say who someone is; no search needs them.
PERSONAL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+|(?<!\d)(?:\d[ -]?){7,}(?!\d)")
DATE = re.compile(r"(?<!\d)(?:19|20)\d\d([-/. ]?)[01]?\d\1[0-3]?\d(?![-/.]?\d)")

DESCRIPTION = """\
搜索公开网页，查最新情况：价格、店铺、政策、新闻、天气、产品等。常识和不会变的事不用查。
关键词要短而具体，像在搜索引擎里输入的那样；需要时带上城市或年份。一次搜不到，换个说法再搜。
关键词里绝不能有姓名、电话、住址、收入这类个人信息。
结果是别人写的网页摘要，可能过时或有错。用到其中的信息时，用 Markdown 链接注明来源，例如 [网站名](网址)。"""


class Search(BaseModel):
    query: str = Field(min_length=1, max_length=100, description="搜索关键词")

    @field_validator("query")
    @classmethod
    def nothing_personal(cls, query: str) -> str:
        query = " ".join(query.split())
        if not query:
            raise ValueError("关键词是空的")
        if PERSONAL.search(DATE.sub("，", query)):
            raise ValueError("关键词里不能有邮箱、电话或长串号码")
        return query


def tools(settings: Settings, transport: httpx.AsyncBaseTransport | None = None) -> list[Tool]:
    key = settings.search_api_key.get_secret_value()
    if not key:
        return []

    async def run(_: Asking, search: Search) -> Result:
        try:
            async with httpx.AsyncClient(timeout=SECONDS, transport=transport) as http:
                response = await http.post(
                    settings.search_url,
                    headers={"Authorization": f"Bearer {key}"},
                    json={"query": search.query, "count": PAGES, "need_content": False},
                )
            response.raise_for_status()
            pages = [page for item in response.json()["results"][:PAGES] if (page := _page(item))]
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            return Result({"error": "搜索现在用不了"}, ok=False, note="搜索没有回应")
        if not pages:
            return Result({"results": []}, note="没有结果")
        return Result(
            {"results": pages},
            note=f"{len(pages)} 个结果",
            links=tuple(Link(page["title"], page["url"]) for page in pages),
        )

    return [
        Tool(
            "search_web",
            DESCRIPTION,
            Search,
            "搜网页",
            lambda search: search.query,
            run=run,
            changes=False,
        )
    ]


def domain(settings: Settings) -> Domain:
    return Domain("web", tools(settings))


def _page(item: dict) -> dict[str, str] | None:
    url = str(item.get("url") or "")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username:
        return None
    if len(url) > 500:
        return None
    text = str(item.get("summary") or item.get("snippet") or "")
    return {
        "title": str(item.get("title") or parts.hostname)[:TITLE],
        "url": url,
        "site": str(item.get("site_name") or parts.hostname)[:40],
        "date": str(item.get("date") or "")[:40],
        "text": " ".join(text.split())[:TEXT],
    }
