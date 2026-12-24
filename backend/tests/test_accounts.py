import asyncio
import io
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import cli
from app.accounts import passwords, service
from app.accounts.models import PairingCode, User
from app.core.clock import now
from app.kernel import api as shared
from app.main import create_app
from tests.conftest import FakeModel

LIN = {"name": "小林", "password": "correct horse"}
WRONG = {**LIN, "password": "wrong horse"}


@pytest.fixture
def client(db, settings):
    with TestClient(create_app(settings, FakeModel(), ()), base_url="http://localhost") as client:
        yield client


@pytest.fixture
def browser(client):
    """Another one, on the same server."""
    return lambda: TestClient(client.app, base_url="http://localhost")


@pytest.fixture
def code(db) -> str:
    with db.begin() as session:
        return service.new_code(session, service.add_user(session, "小林").id)


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def phone(client) -> dict:
    """Paired by whoever is signed in there. The headers it sends."""
    code = client.post("/api/pairing-code").json()["code"]
    return bearer(client.post("/api/pair", json={"code": code}).json()["token"])


def test_signing_up_signs_in(client, browser):
    assert client.get("/api/me").status_code == 401
    answer = client.post("/api/sign-up", json={**LIN, "timezone": "Europe/Berlin"})
    assert answer.json() == {"name": "小林"}
    cookie = answer.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    me = client.get("/api/me").json()
    assert (me["name"], me["timezone"]) == ("小林", "Europe/Berlin")
    other = browser()
    assert other.post("/api/sign-in", json=WRONG).status_code == 400
    assert other.get("/api/me").status_code == 401
    assert other.post("/api/sign-in", json=LIN).json() == {"name": "小林"}
    assert other.get("/api/me").json() == me
    assert client.post("/api/sign-out").status_code == 204
    assert client.get("/api/me").status_code == 401 and other.get("/api/me").status_code == 200


def test_a_name_is_the_same_however_it_is_typed(client, browser):
    assert client.post("/api/sign-up", json={**LIN, "name": " Lin\u200b  1 "}).json() == {
        "name": "Lin 1"
    }
    for typed in ("lin 1", "LIN 1", "Ｌｉｎ　１"):
        assert browser().post("/api/sign-in", json={**LIN, "name": typed}).status_code == 200
        assert browser().post("/api/sign-up", json={**LIN, "name": typed}).status_code == 409


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"name": " \u200b"}, "用户名要 1 到 40 个字"),
        ({"name": "长" * 41}, "用户名要 1 到 40 个字"),
        ({"name": "\ufdfa" * 3}, "用户名要 1 到 40 个字"),  # One letter that stands for eighteen.
        ({"password": "1234567"}, "密码要 8 到 128 位"),
        ({"password": "1" * 129}, "密码要 8 到 128 位"),
    ],
)
def test_what_cannot_be_used_is_said(client, change, why):
    answer = client.post("/api/sign-up", json={**LIN, **change})
    assert (answer.status_code, answer.json()["detail"]) == (400, why)


def test_odd_input_does_no_harm(client):
    odd = {"name": "a\x00b", "password": "\x00" * 8, "timezone": "../../etc/passwd"}
    assert client.post("/api/sign-up", json=odd).status_code == 200
    assert client.get("/api/me").json()["timezone"] == "Asia/Shanghai"
    half = b'{"name": "x", "password": "\\ud800aaaaaaaa"}'
    json = {"Content-Type": "application/json"}
    answer = client.post("/api/sign-up", content=half, headers=json)
    assert (answer.status_code, answer.json()) == (422, {"detail": "发来的内容不对"})
    # Sent from a page elsewhere without asking the server first, so it must not count.
    for headers in ({}, {"Content-Type": "text/plain"}):
        whole = b'{"name": "x", "password": "correct horse"}'
        assert client.post("/api/sign-up", content=whole, headers=headers).status_code == 422


def test_one_name_wanted_by_many_at_once(client, browser):
    with ThreadPoolExecutor(6) as pool:
        wants = [browser() for _ in range(6)]
        got = list(pool.map(lambda b: b.post("/api/sign-up", json=LIN).status_code, wants))
    assert sorted(got) == [200] + [409] * 5


def test_guessing_passwords_is_stopped_even_all_at_once(client, browser, db):
    client.post("/api/sign-up", json=LIN)
    client.post("/api/sign-out")
    client.post("/api/sign-up", json={**LIN, "name": "小周"})
    with ThreadPoolExecutor(8) as pool:
        tries = [browser() for _ in range(16)]
        got = list(pool.map(lambda b: b.post("/api/sign-in", json=WRONG).status_code, tries))
    assert sorted(got) == [400] * 10 + [429] * 6
    assert browser().post("/api/sign-in", json=LIN).status_code == 429
    # Nobody else is held up, and a password set on the server counts from zero.
    assert browser().post("/api/sign-in", json={**LIN, "name": "小周"}).status_code == 200
    with db.begin() as session:
        user = service.find(session, "小林")
        service.set_password(session, user.id, service.new_password("another horse"))
    new = {**LIN, "password": "another horse"}
    assert browser().post("/api/sign-in", json=new).status_code == 200


def test_signing_in_often_is_not_guessing(client, browser):
    client.post("/api/sign-up", json=LIN)
    assert {browser().post("/api/sign-in", json=LIN).status_code for _ in range(15)} == {200}


def test_another_password_ends_other_browsers_and_codes_but_not_phones(client, browser):
    client.post("/api/sign-up", json=LIN)
    paired, other = phone(client), browser()
    other.post("/api/sign-in", json=LIN)
    code = other.post("/api/pairing-code").json()["code"]
    change = {"current": "wrong horse", "new": "another horse"}
    assert client.post("/api/password", json=change).status_code == 400
    change["current"] = LIN["password"]
    assert client.post("/api/password", json={**change, "new": "short"}).status_code == 400
    assert other.get("/api/me").status_code == 200
    assert client.post("/api/password", json=change).status_code == 204
    assert client.get("/api/me").status_code == 200
    assert other.get("/api/me").status_code == 401
    assert client.post("/api/pair", json={"code": code}).status_code == 400
    assert browser().get("/api/me", headers=paired).status_code == 200
    assert other.post("/api/sign-in", json=LIN).status_code == 400
    assert other.post("/api/sign-in", json={**LIN, "password": "another horse"}).is_success


def test_a_password_changed_meanwhile_does_not_let_in(db, client):
    client.post("/api/sign-up", json=LIN)
    with db.begin() as session:
        user = service.find(session, "小林")
        before, device = user.password_hash, service.devices(session, user.id)[0].id
        assert service.set_password(session, user.id, "new", was=before)
    with db.begin() as session:
        assert service.sign_in(session, user.id, before, "网页") is None
        assert service.code_for(session, user.id, device) is None
        assert not service.set_password(session, user.id, "newer", was=before)


def test_a_change_of_password_waits_for_who_is_just_getting_in(db, client):
    client.post("/api/sign-up", json=LIN)
    with db.begin() as session:
        user = service.find(session, "小林")
    with ThreadPoolExecutor(1) as pool:

        def change():
            with db.begin() as session:
                return service.set_password(session, user.id, "new")

        with db.begin() as session:
            assert service.sign_in(session, user.id, user.password_hash, "网页")
            changing = pool.submit(change)
            with pytest.raises(TimeoutError):
                changing.result(0.3)
        assert changing.result(5)
    with db.begin() as session:
        assert service.devices(session, user.id) == []


def test_a_page_of_another_account_does_not_write_into_this_one(client):
    """Two tabs, one cookie: in one of them the account was changed."""
    client.post("/api/sign-up", json=LIN)
    before = {"X-Account": client.get("/api/me").json()["id"]}
    assert client.get("/api/me", headers=before).status_code == 200
    client.post("/api/sign-up", json={**LIN, "name": "小周"})
    say = {"client_id": "00000000-0000-4000-8000-000000000001", "text": "小林的话"}
    assert client.post("/api/messages", json=say, headers=before).status_code == 401
    assert client.get("/api/messages").json()["messages"] == []


def test_signing_in_over_an_account_leaves_no_device_behind(client, db):
    client.post("/api/sign-up", json=LIN)
    client.post("/api/sign-in", json=LIN)
    client.post("/api/sign-up", json={**LIN, "name": "小周"})
    with db.begin() as session:
        found = [
            len(service.devices(session, service.find(session, name).id))
            for name in ("小林", "小周")
        ]
    assert found == [0, 1]


@pytest.mark.parametrize(
    ("change", "is_open"),
    [
        ({}, True),
        ({"sign_up": False}, False),
        # Forgotten by someone who gave it a name of its own.
        ({"allowed_hosts": ["localhost", "agent.example"]}, False),
        ({"cookie_secure": True}, False),
        ({"cookie_secure": True, "sign_up": True}, True),
    ],
)
def test_strangers_make_no_accounts(db, settings, change, is_open):
    app = create_app(settings.model_copy(update=change), FakeModel(), ())
    with TestClient(app, base_url="http://localhost") as client:
        assert client.post("/api/sign-up", json=LIN).status_code == (200 if is_open else 403)


def test_a_code_lets_a_phone_in_once(client, code):
    # As people type it: lower case, a space instead of the dash. The app sends more than that.
    body = {"code": code.lower().replace("-", " "), "device_name": "手机", "want_token": True}
    answer = client.post("/api/pair", json=body).json()
    assert answer["name"] == "小林"
    assert client.get("/api/me").status_code == 401
    assert client.get("/api/me", headers=bearer(answer["token"])).json()["name"] == "小林"
    assert client.post("/api/pair", json=body).status_code == 400
    assert client.post("/api/sign-out", headers=bearer(answer["token"])).status_code == 204
    assert client.get("/api/me", headers=bearer(answer["token"])).status_code == 401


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
    ways_in = {"POST /api/pair", "POST /api/sign-in", "POST /api/sign-up"}
    assert open_ones == {"GET /api/health", *ways_in}
    assert all_ones > 25


def test_old_codes_do_not_work(client, db, code):
    with db.begin() as session:
        session.query(PairingCode).update({"expires_at": now() - timedelta(seconds=1)})
    assert client.post("/api/pair", json={"code": code}).status_code == 400
    client.post("/api/sign-up", json={**LIN, "name": "小周"})
    first, second = (client.post("/api/pairing-code").json()["code"] for _ in range(2))
    assert client.post("/api/pair", json={"code": first}).status_code == 400
    assert client.post("/api/pair", json={"code": second}).json()["name"] == "小周"


def test_guessing_codes_is_stopped(client, code):
    for _ in range(10):
        assert client.post("/api/pair", json={"code": "AAAA-AAAA"}).status_code == 400
    assert client.post("/api/pair", json={"code": code}).status_code == 429


def test_a_lost_phone_is_shut_out(client, browser):
    client.post("/api/sign-up", json=LIN)
    paired = phone(client)
    here, lost = client.get("/api/devices").json()
    assert here["here"] and not here["is_phone"] and lost["is_phone"] and not lost["here"]
    other = browser()
    other.post("/api/sign-up", json={**LIN, "name": "小周"})
    assert other.delete(f"/api/devices/{lost['id']}").status_code == 204
    assert client.get("/api/me", headers=paired).status_code == 200  # Not theirs to remove.
    # With a code to come back with.
    code = client.post("/api/pairing-code", headers=paired).json()["code"]
    for _ in range(2):
        assert client.delete(f"/api/devices/{lost['id']}").status_code == 204
    assert client.post("/api/pair", json={"code": code}).status_code == 400
    assert browser().get("/api/me", headers=paired).status_code == 401
    assert client.get("/api/devices").json() == [here]


def test_secrets_are_not_stored(db):
    kept = service.new_password("correct horse")
    with db.begin() as session:
        _, token = service.sign_up(session, "小林", "", kept, "网页")
        code = service.new_code(session, service.find(session, "小林").id)
    with db.begin() as session:
        rows = session.connection().exec_driver_sql(
            "SELECT (SELECT string_agg(row_to_json(u)::text, '') FROM users u)"
            " || (SELECT string_agg(row_to_json(d)::text, '') FROM devices d)"
            " || (SELECT string_agg(row_to_json(p)::text, '') FROM pairing_codes p)"
        )
        stored = rows.scalar_one()
    assert kept in stored and service.new_password("correct horse") != kept
    for secret in ("correct horse", token, code.replace("-", "")):
        assert secret not in stored


def test_a_password_kept_at_another_cost_still_fits(monkeypatch):
    before = service.new_password("correct horse")
    monkeypatch.setattr(passwords, "COST", 2**5)
    assert passwords.matches("correct horse", before)
    assert not passwords.matches("wrong horse", before)


def test_other_host_names_are_refused(client):
    assert client.get("/api/health", headers={"Host": "evil.example"}).status_code == 400
    assert client.get("/api/health").json() == {"status": "ok"}


def test_the_command_line(db, settings, client, monkeypatch, capsys):
    def run(*args, typed="correct horse\n"):
        monkeypatch.setattr("sys.stdin", io.StringIO(typed))
        return cli.main(list(args)), capsys.readouterr().out

    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    assert run("pair", "小林")[0] == run("devices", "小林")[0] == run("password", "小林")[0] == 1
    assert run("add", "小林", typed="short\n")[0] == 1
    assert run("add", "小林", "--timezone", "Asia/Tokio")[0] == 1
    assert run("add", "小林")[0] == 0
    assert run("add", "小林")[0] == 1
    assert client.post("/api/sign-in", json=LIN).status_code == 200
    paired = phone(client)
    done, out = run("pair", "小林")
    assert done == 0 and "10 分钟内有效" in out
    assert "小林\t2 台设备" in run("list")[1]

    assert run("password", "小林", typed="another horse\n")[0] == 0
    assert client.get("/api/me").status_code == 401
    assert client.get("/api/me", headers=paired).status_code == 200
    listed = run("devices", "小林")[1]
    assert listed.count("\n") == 1 and "手机" in listed
    assert run("remove", "小林", "3")[0] == 1
    assert run("remove", "小林", listed.split()[0])[0] == 0
    assert client.get("/api/me", headers=paired).status_code == 401
    with db.begin() as session:
        assert passwords.matches("another horse", session.query(User).one().password_hash)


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
            user = service.find(session, "小林").id
            service.sign_out(session, user, service.devices(session, user)[0].id)
        async for _ in lines:
            pass
