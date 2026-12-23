import asyncio
import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import cli
from app.accounts import service
from app.accounts.models import PairingCode
from app.core.clock import now
from app.kernel import api as shared
from app.main import create_app
from tests.conftest import FakeModel


@pytest.fixture
def client(db, settings):
    with TestClient(create_app(settings, FakeModel(), ()), base_url="http://localhost") as client:
        yield client


@pytest.fixture
def code(db) -> str:
    with db.begin() as session:
        service.add_user(session, "小林")
        return service.new_code(session, "小林")


def test_a_code_lets_a_browser_in_once(client, code):
    assert client.get("/api/me").status_code == 401
    # As people type it: lower case, a space instead of the dash.
    answer = client.post("/api/pair", json={"code": code.lower().replace("-", " ")})
    assert answer.json() == {"name": "小林", "token": None}
    cookie = answer.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert client.get("/api/me").json()["name"] == "小林"
    client.cookies.clear()
    assert client.post("/api/pair", json={"code": code}).status_code == 400


def test_without_a_token_nothing_else_answers(db, settings):
    """On the phone, other apps can reach the port of its tunnel as well."""
    app = create_app(settings, FakeModel())
    with TestClient(app, base_url="http://localhost") as client:
        open_ones, all_ones = set(), 0
        for path, operations in app.openapi()["paths"].items():
            for method in operations:
                all_ones += 1
                answer = client.request(method, re.sub(r"{\w+}", "1", path))
                if answer.status_code != 401:
                    open_ones.add(f"{method.upper()} {path}")
    assert open_ones == {"GET /api/health", "POST /api/pair"}
    assert all_ones > 25


def test_a_phone_gets_a_token_and_signing_out_ends_it(client, code):
    token = client.post("/api/pair", json={"code": code, "want_token": True}).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/me", headers=headers).status_code == 200
    assert client.post("/api/sign-out", headers=headers).status_code == 204
    assert client.get("/api/me", headers=headers).status_code == 401


def test_old_codes_do_not_work(client, db, code):
    with db.begin() as session:
        session.query(PairingCode).update({"expires_at": now() - timedelta(seconds=1)})
    assert client.post("/api/pair", json={"code": code}).status_code == 400
    with db.begin() as session:
        first = service.new_code(session, "小林")
    with db.begin() as session:
        second = service.new_code(session, "小林")
    assert client.post("/api/pair", json={"code": first}).status_code == 400
    assert client.post("/api/pair", json={"code": second}).status_code == 200


def test_guessing_codes_is_stopped(client, code):
    for _ in range(10):
        assert client.post("/api/pair", json={"code": "AAAA-AAAA"}).status_code == 400
    assert client.post("/api/pair", json={"code": code}).status_code == 429


def test_a_lost_phone_is_shut_out(client, db, code, settings, monkeypatch, capsys):
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    token = client.post("/api/pair", json={"code": code, "want_token": True}).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert cli.main(["devices", "小林"]) == 0
    listed = capsys.readouterr().out
    assert "手机" in listed and token not in listed
    assert cli.main(["remove", "小林", "3"]) == cli.main(["devices", "小周"]) == 1
    assert client.get("/api/me", headers=headers).status_code == 200
    assert cli.main(["remove", "小林", listed.split()[0]]) == 0
    assert client.get("/api/me", headers=headers).status_code == 401


def test_secrets_are_not_stored(db, code):
    with db.begin() as session:
        _, token = service.pair(session, code, "手机")
    with db.begin() as session:
        rows = session.connection().exec_driver_sql(
            "SELECT row_to_json(d)::text || (SELECT string_agg(row_to_json(p)::text, '') "
            "FROM pairing_codes p) FROM devices d"
        )
        stored = rows.scalar_one()
    assert token not in stored and code.replace("-", "") not in stored


def test_other_host_names_are_refused(client):
    assert client.get("/api/health", headers={"Host": "evil.example"}).status_code == 400
    assert client.get("/api/health").json() == {"status": "ok"}


def test_the_command_line_makes_accounts_and_codes(db, settings, monkeypatch, capsys):
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    assert cli.main(["pair", "小林"]) == 1
    assert cli.main(["add", "小林"]) == 0
    assert cli.main(["add", "小林"]) == 1
    assert cli.main(["pair", "小林"]) == 0
    assert "10 分钟内有效" in capsys.readouterr().out


@pytest.mark.anyio
async def test_one_that_was_shut_out_hears_no_more(serve, db, monkeypatch):
    async def nothing_new(news, every):
        await asyncio.sleep(0.02)
        return False

    monkeypatch.setattr(shared, "CHECK_SECONDS", 0)
    monkeypatch.setattr(shared, "heard", nothing_new)
    async with (
        serve(FakeModel()) as device,
        asyncio.timeout(5),
        device.http.stream("GET", "/api/updates") as stream,
    ):
        lines = stream.aiter_lines()
        for _ in range(6):
            await anext(lines)
        with db.begin() as session:
            service.sign_out(session, service.devices(session, "小林")[0].id)
        async for _ in lines:
            pass
