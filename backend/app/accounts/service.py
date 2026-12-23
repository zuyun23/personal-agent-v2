"""Who may use the assistant. There is no sign-up and no password: an account is made on the
server, and a device gets in with a pairing code made there too."""

import hashlib
import secrets
from collections.abc import Sequence
from datetime import timedelta
from uuid import UUID

from sqlalchemy import Select, delete, select, update
from sqlalchemy.orm import Session

from app.accounts.models import Device, PairingCode, User
from app.core.clock import now

CODE_LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # without 0/O, 1/I/L
CODE_LENGTH = 8
CODE_LIFETIME = timedelta(minutes=10)
SEEN_EVERY = timedelta(minutes=5)


class NoSuchUser(Exception):
    pass


class NameTaken(Exception):
    pass


def _hash(secret: str) -> str:
    # Codes and tokens are random, so a plain hash is enough; they are not passwords.
    return hashlib.sha256(secret.encode()).hexdigest()


def _tidy(code: str) -> str:
    return "".join(c for c in code.upper() if c.isalnum())


def add_user(session: Session, name: str, timezone: str = "Asia/Shanghai") -> User:
    name = name.strip()
    if session.scalar(select(User.id).where(User.name == name)):
        raise NameTaken(name)
    user = User(name=name, timezone=timezone)
    session.add(user)
    session.flush()
    return user


def new_code(session: Session, name: str) -> str:
    """A code for this user's next device, shown as XXXX-XXXX. Earlier unused ones stop working."""
    user = session.scalar(select(User).where(User.name == name.strip()))
    if user is None:
        raise NoSuchUser(name)
    session.execute(delete(PairingCode).where(PairingCode.user_id == user.id))
    code = "".join(secrets.choice(CODE_LETTERS) for _ in range(CODE_LENGTH))
    session.add(
        PairingCode(user_id=user.id, code_hash=_hash(code), expires_at=now() + CODE_LIFETIME)
    )
    return f"{code[:4]}-{code[4:]}"


def pair(
    session: Session, code: str, device_name: str, is_phone: bool = False
) -> tuple[Device, str] | None:
    """Trade a code for a device token. None when the code is wrong, used or too old."""
    user_id = session.scalar(
        update(PairingCode)
        .where(
            PairingCode.code_hash == _hash(_tidy(code)),
            PairingCode.used_at.is_(None),
            PairingCode.expires_at > now(),
        )
        .values(used_at=now())
        .returning(PairingCode.user_id)
    )
    if user_id is None:
        return None
    token = secrets.token_urlsafe(32)
    device = Device(
        user_id=user_id,
        name=device_name.strip()[:80] or "设备",
        token_hash=_hash(token),
        is_phone=is_phone,
    )
    session.add(device)
    session.flush()
    return device, token


def signed_in(session: Session, token: str) -> tuple[User, UUID] | None:
    """The user a token belongs to, and the device."""
    row = session.execute(
        select(User, Device)
        .join(Device, Device.user_id == User.id)
        .where(Device.token_hash == _hash(token))
    ).first()
    if row is None:
        return None
    user, device = row
    if now() - device.last_seen_at > SEEN_EVERY:
        device.last_seen_at = now()
    return user, device.id


def let_in(session: Session, device_id: UUID) -> bool:
    """Whether it still is."""
    return session.get(Device, device_id) is not None


def with_phone(session: Session) -> Sequence[User]:
    """The users that can be reached."""
    return session.scalars(select(User).where(_phones().exists())).all()


def has_phone(session: Session, user_id: UUID) -> bool:
    return bool(session.scalar(select(User.id).where(User.id == user_id, _phones().exists())))


def _phones() -> Select[tuple[UUID]]:
    return select(Device.id).where(Device.user_id == User.id, Device.is_phone).correlate(User)


def devices(session: Session, name: str) -> Sequence[Device]:
    user = session.scalar(select(User).where(User.name == name.strip()))
    if user is None:
        raise NoSuchUser(name)
    query = select(Device).where(Device.user_id == user.id).order_by(Device.created_at)
    return session.scalars(query).all()


def sign_out(session: Session, device_id: UUID) -> None:
    session.execute(delete(Device).where(Device.id == device_id))
