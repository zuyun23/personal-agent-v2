import hashlib
import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.accounts import service
from app.main import create_app
from app.phone import api, oldest
from app.phone.models import Crash
from tests.conftest import FakeModel


@pytest.fixture
def phone(db, settings, tmp_path):
    settings = settings.model_copy(update={"phone_releases": tmp_path})
    with db.begin() as session:
        user = service.add_user(session, "小林")
        _, token = service.pair(session, service.new_code(session, user.id), "手机")
    with TestClient(create_app(settings, FakeModel(), ()), base_url="http://localhost") as client:
        client.headers["Authorization"] = f"Bearer {token}"
        yield client


def publish(folder, code, content=b"package"):
    (folder / f"app-{code}.apk").write_bytes(content)
    about = {"code": code, "name": "1.0", "file": f"app-{code}.apk", "size": len(content)}
    about["sha256"] = hashlib.sha256(content).hexdigest()
    (folder / "latest.json").write_text(json.dumps(about))


def test_a_new_version_is_found_and_fetched(phone, tmp_path):
    assert phone.get("/api/phone/release").json() is None
    publish(tmp_path, 7)
    found = phone.get("/api/phone/release").json()
    assert (found["code"], found["size"]) == (7, 7)
    package = phone.get("/api/phone/release/7")
    assert hashlib.sha256(package.content).hexdigest() == found["sha256"]
    # A phone that saw 7 must not be given 8 in its place.
    publish(tmp_path, 8, b"newer")
    assert phone.get("/api/phone/release/7").status_code == 404
    phone.headers.pop("Authorization")
    assert phone.get("/api/phone/release").status_code == 401


@pytest.mark.parametrize("file", ["../secret.apk", "/etc/passwd", "a/b.apk", ".env"])
def test_nothing_but_the_package_is_served(phone, tmp_path, file):
    publish(tmp_path, 7)
    about = json.loads((tmp_path / "latest.json").read_text()) | {"file": file}
    (tmp_path / "latest.json").write_text(json.dumps(about))
    assert phone.get("/api/phone/release").json() is None
    (tmp_path / "latest.json").write_text("{half")
    assert phone.get("/api/phone/release").json() is None


def test_one_that_is_too_old_can_only_update_itself(phone, tmp_path, monkeypatch):
    publish(tmp_path, 7)
    monkeypatch.setattr(oldest, "OLDEST", 7)
    for version, status in (("6", 426), ("7", 200), ("", 200), ("x" * 5000, 200)):
        old = {"X-Phone-Version": version}
        assert phone.get("/api/me", headers=old).status_code == status
        for path in ("/api/health", "/api/phone/release", "/api/phone/release/7"):
            assert phone.get(path, headers=old).status_code == 200


def test_crashes_are_kept_once_and_not_for_ever(phone, db, monkeypatch):
    monkeypatch.setattr(api, "MOST_KEPT", 3)
    reports = [
        {
            "id": str(uuid4()),
            "at": f"2026-12-0{day}T10:00:00+08:00",
            "version": "1.0 (7)",
            "system": "Android 15",
            "trace": "NullPointerException\n at Chat.show",
        }
        for day in range(1, 6)
    ]
    for report in [*reports, reports[-1]]:
        assert phone.post("/api/phone/crashes", json=report).status_code == 204
    with db.begin() as session:
        assert session.scalar(select(func.count()).select_from(Crash)) == 3
        assert session.scalar(select(func.min(Crash.at))).day == 3
    # The phone's clock was wrong for a while: what comes later is still kept.
    early = [r | {"id": str(uuid4()), "at": "2001-01-01T10:00:00Z"} for r in reports[:3]]
    for report in early:
        phone.post("/api/phone/crashes", json=report)
    with db.begin() as session:
        assert session.scalar(select(func.max(Crash.at))).year == 2001
    too_long = reports[0] | {"trace": "x" * 9000}
    assert phone.post("/api/phone/crashes", json=too_long).status_code == 422
