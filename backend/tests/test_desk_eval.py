"""An eval is not to spend the user's money on searches, nor to hear another web each day."""

from dataclasses import replace

import pytest
from pydantic import SecretStr

from app.domains import web
from app.kernel.domain import Result
from evals.desk import offline

pytestmark = pytest.mark.anyio


async def test_the_real_web_is_not_asked(settings, monkeypatch):
    def client(*_, **__):
        raise AssertionError("asked the real web")

    monkeypatch.setattr(web.httpx, "AsyncClient", client)
    [real] = web.tools(settings.model_copy(update={"search_api_key": SecretStr("k")}))
    came = await offline(real).run(None, web.Search(query="天气"))
    assert not came.ok

    async def pages(asking, arguments):
        return Result({"results": ["a page of its own"]})

    own = replace(real, run=pages)
    assert offline(own) is own
