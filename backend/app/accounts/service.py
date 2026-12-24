"""Who may use the assistant, and on which devices. A browser gets in with a name and a password,
a phone with a pairing code that someone signed in asked for. From then on each has a token."""

import hashlib
import secrets
import unicodedata
from collections.abc import Sequence
from datetime import timedelta
from uuid import UUID
from zoneinfo import available_timezones

from sqlalchemy import Select, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.accounts import passwords
from app.accounts.models import NAME, Device, PairingCode, User
from app.core.clock import now
from app.core.text import one_line

CODE_LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # without 0/O, 1/I/L
CODE_LENGTH = 8
CODE_LIFETIME = timedelta(minutes=10)
SEEN_EVERY = timedelta(minutes=5)
SHORTEST, LONGEST = 8, 128  # passwords
ZONE = "Asia/Shanghai"


class NameTaken(Exception):
    pass


class Unfit(Exception):
    """A name or a password that cannot be used, with the reason to show."""


def _hash(secret: str) -> str:
    # Codes and tokens are random, so a plain hash is enough; they are not passwords.
    return hashlib.sha256(secret.encode()).hexdigest()


def _tidy(code: str) -> str:
    return "".join(c for c in code.upper() if c.isalnum())


def new_password(password: str) -> str:
    """What to keep of it. Takes a while: not inside a transaction."""
    if not SHORTEST <= len(password) <= LONGEST:
        raise Unfit(f"密码要 {SHORTEST} 到 {LONGEST} 位")
    return passwords.make(password)


def add_user(
    session: Session, name: str, timezone: str = ZONE, password_hash: str | None = None
) -> User:
    name = _name(name)
    if not name or len(name) > NAME:
        raise Unfit(f"用户名要 1 到 {NAME} 个字")
    if timezone not in available_timezones():
        raise Unfit(f"没有这个时区：{timezone}")
    # Two may ask for the same name at once; the database lets one of them have it.
    user = session.scalar(
        insert(User)
        .values(
            name=name,
            timezone=timezone,
            password_hash=password_hash,
        )
        .on_conflict_do_nothing()
        .returning(User)
    )
    if user is None:
        raise NameTaken(name)
    return user


def find(session: Session, name: str) -> User | None:
    return session.scalar(select(User).where(func.lower(User.name) == func.lower(_name(name))))


def _name(name: str) -> str:
    return one_line(unicodedata.normalize("NFKC", name), NAME + 1)


def set_password(
    session: Session,
    user_id: UUID,
    password_hash: str,
    *,
    was: str | None = None,
    keep: UUID | None = None,
) -> bool:
    """Signs out every browser but `keep`, and ends codes not used yet. Phones stay: they never
    knew the password. With `was`, only if that is still the one before."""
    change = update(User).where(User.id == user_id).values(password_hash=password_hash)
    if was is not None:
        change = change.where(User.password_hash == was)
    if session.scalar(change.returning(User.id)) is None:
        return False
    browsers = delete(Device).where(Device.user_id == user_id, Device.is_phone.is_(False))
    session.execute(browsers.where(Device.id != keep) if keep else browsers)
    session.execute(delete(PairingCode).where(PairingCode.user_id == user_id))
    return True


def sign_up(
    session: Session, name: str, timezone: str, password_hash: str, device_name: str
) -> tuple[str, str]:
    """The name as it was kept, and a token for the browser."""
    # Nobody chose it: the browser says it by itself, and some say what nobody knows.
    zone = timezone if timezone in available_timezones() else ZONE
    user = add_user(session, name, zone, password_hash)
    return user.name, _admit(session, user.id, device_name, is_phone=False)


def sign_in(session: Session, user_id: UUID, checked: str, device_name: str) -> str | None:
    """A token for a browser whose password was right for the value `checked`. None when the
    password was changed since then. The lock makes a change wait, which then ends this too."""
    same = select(User.id).where(User.id == user_id, User.password_hash == checked)
    if session.scalar(same.with_for_update(read=True)) is None:
        return None
    return _admit(session, user_id, device_name, is_phone=False)


def _admit(session: Session, user_id: UUID, name: str, is_phone: bool) -> str:
    token = secrets.token_urlsafe(32)
    session.add(
        Device(
            user_id=user_id,
            name=name.strip()[:80] or "设备",
            token_hash=_hash(token),
            is_phone=is_phone,
        )
    )
    session.flush()
    return token


def code_for(session: Session, user_id: UUID, device_id: UUID) -> str | None:
    """None when the device that asks was shut out meanwhile. The lock makes a change of the
    password wait, which then ends this code too."""
    _alone(session, user_id)
    if not let_in(session, device_id):
        return None
    return new_code(session, user_id)


def _alone(session: Session, user_id: UUID) -> None:
    session.scalar(select(User.id).where(User.id == user_id).with_for_update())


def new_code(session: Session, user_id: UUID) -> str:
    """Shown as XXXX-XXXX. Earlier ones that were not used stop working."""
    session.execute(delete(PairingCode).where(PairingCode.user_id == user_id))
    code = "".join(secrets.choice(CODE_LETTERS) for _ in range(CODE_LENGTH))
    session.add(
        PairingCode(user_id=user_id, code_hash=_hash(code), expires_at=now() + CODE_LIFETIME)
    )
    return f"{code[:4]}-{code[4:]}"


def pair(session: Session, code: str, device_name: str) -> tuple[str, str] | None:
    """Trade a code for the name of the account and a phone's token. None when the code is
    wrong, used or too old."""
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
    token = _admit(session, user_id, device_name, is_phone=True)
    return session.get_one(User, user_id).name, token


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


def devices(session: Session, user_id: UUID) -> Sequence[Device]:
    query = select(Device).where(Device.user_id == user_id).order_by(Device.created_at)
    return session.scalars(query).all()


def forget(session: Session, token: str) -> None:
    session.execute(delete(Device).where(Device.token_hash == _hash(token)))


def sign_out(session: Session, user_id: UUID, device_id: UUID) -> None:
    session.execute(delete(Device).where(Device.id == device_id, Device.user_id == user_id))


def shut_out(session: Session, user_id: UUID, device_id: UUID) -> None:
    """By another device. Codes go too: it may have asked for one to come back with."""
    _alone(session, user_id)
    sign_out(session, user_id, device_id)
    session.execute(delete(PairingCode).where(PairingCode.user_id == user_id))
