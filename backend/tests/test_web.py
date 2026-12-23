import json

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from app.core.clock import now
from app.core.config import Settings
from app.domains import web
from app.kernel.domain import Asking

pytestmark = pytest.mark.anyio
ASKING = Asking(None, "Asia/Shanghai", now())


def search(reply, seen=None):
    def handle(request):
        if seen is not None:
            seen.append(json.loads(request.content))
        if isinstance(reply, Exception):
            raise reply
        return reply

    settings = Settings(_env_file=None, database_url="x", search_api_key=SecretStr("k"))
    return web.tools(settings, httpx.MockTransport(handle))[0]


async def test_pages_are_passed_on_without_odd_addresses():
    seen = []
    pages = [
        {
            "title": "好页",
            "url": "https://a.example/1",
            "summary": "内 容\n很好",
            "site_name": "甲",
        },
        {"title": "坏页", "url": "javascript:alert(1)"},
        {"title": "假页", "url": "https://bank.example@evil.example/"},
    ]
    tool = search(httpx.Response(200, json={"results": pages}), seen)
    result = await tool.run(ASKING, web.Search(query=" 淮扬菜   上海 "))
    assert seen[0]["query"] == "淮扬菜 上海"
    assert [p["url"] for p in result.data["results"]] == ["https://a.example/1"]
    assert result.data["results"][0]["text"] == "内 容 很好"
    assert result.note == "1 个结果" and result.links[0].title == "好页"


@pytest.mark.parametrize(
    "reply", [httpx.Response(500), httpx.ConnectError("x"), httpx.Response(200, json=[])]
)
async def test_a_search_that_fails_says_so(reply):
    result = await search(reply).run(ASKING, web.Search(query="天气"))
    assert not result.ok and result.links == ()


@pytest.mark.parametrize(
    "query",
    ["", "  ", "xiaolin@example.com 是谁", "138 0013 8000 归属地", "2026-12-26-8000", "x" * 101],
)
def test_personal_details_are_not_searched(query):
    with pytest.raises(ValidationError):
        web.Search(query=query)


@pytest.mark.parametrize(
    "query", ["2026-12-26 上海 天气", "20261226 车票", "iPhone 17 价格 5999", "上海 地铁 14 号线"]
)
def test_ordinary_numbers_are_fine(query):
    assert web.Search(query=query).query == query


def test_without_a_key_there_is_no_search():
    assert web.tools(Settings(_env_file=None, database_url="x")) == []
