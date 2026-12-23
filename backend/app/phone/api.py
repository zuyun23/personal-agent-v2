"""What the Android app needs for itself: its own new versions, which reach it over the same
connection as everything else, and a place to report that it crashed."""

import json
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import AwareDatetime, BaseModel, Field, ValidationError
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from app.accounts.api import Me
from app.core.http import Db
from app.core.text import Sent
from app.phone.models import MOST_TRACE, Crash

MOST_KEPT = 50
APK = "application/vnd.android.package-archive"

router = APIRouter(prefix="/api/phone", tags=["phone"])


class Release(BaseModel):
    """Written next to the package when it is built: see android/release.sh."""

    code: int = Field(gt=0)
    name: str = Field(max_length=40)
    # The file, in the same folder. A new version is a new file, so that one being downloaded
    # is never changed underneath.
    file: str = Field(pattern=r"^[\w.-]+\.apk$")
    size: int = Field(gt=0)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    news: str = Field("", max_length=500)


def _release(request: Request) -> tuple[Path, Release] | None:
    folder = request.app.state.settings.phone_releases
    if folder is None:
        return None
    try:
        release = Release.model_validate(json.loads((folder / "latest.json").read_text()))
    except (OSError, ValueError, ValidationError):
        return None  # None published, or a new one is just being copied.
    path = folder / release.file
    return (path, release) if path.is_file() else None


@router.get("/release")
def release(me: Me, request: Request) -> Release | None:
    found = _release(request)
    return found[1] if found else None


@router.get("/release/{code}")
def package(code: int, me: Me, request: Request) -> FileResponse:
    found = _release(request)
    if found is None or found[1].code != code:
        raise HTTPException(404, "没有这个版本")
    return FileResponse(found[0], media_type=APK)


class Report(BaseModel):
    id: UUID
    at: AwareDatetime
    version: Sent = Field(max_length=40)
    system: Sent = Field("", max_length=80)
    trace: Sent = Field(min_length=1, max_length=MOST_TRACE)


@router.post("/crashes", status_code=204)
def crashed(report: Report, me: Me, db: Db) -> None:
    new = insert(Crash).values(user_id=me.user_id, **report.model_dump())
    # By the server's clock: the phone's may have been wrong.
    kept = select(Crash.id).where(Crash.user_id == me.user_id).order_by(Crash.told_at.desc())
    with db.begin() as session:
        session.execute(new.on_conflict_do_nothing())
        session.execute(
            delete(Crash)
            .where(Crash.user_id == me.user_id, Crash.id.not_in(kept.limit(MOST_KEPT)))
            .execution_options(synchronize_session=False)
        )
