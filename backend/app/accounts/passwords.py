"""Passwords, kept only as a salted scrypt value. Slow on purpose, for whoever steals the
database; so never call these inside a transaction, and from the server only through `aside`."""

import asyncio
import hashlib
import hmac
import secrets
import unicodedata
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

# About 0.3 seconds and 32 MB for each. Kept with every value, so they can be raised later.
COST, BLOCK, LANES = 2**15, 8, 3

# So many are worked out at a time. The rest wait without holding a thread others need.
_pool = ThreadPoolExecutor(2, "password")


async def aside[**P, T](work: Callable[P, T], *args: P.args, **more: P.kwargs) -> T:
    return await asyncio.get_running_loop().run_in_executor(_pool, lambda: work(*args, **more))


def _scrypt(password: str, salt: bytes, cost: int, block: int, lanes: int) -> bytes:
    # The same letters can be typed as different characters, depending on the keyboard.
    typed = unicodedata.normalize("NFKC", password).encode()
    room = 256 * cost * block  # Twice what it takes. Python allows less than that by itself.
    return hashlib.scrypt(typed, salt=salt, n=cost, r=block, p=lanes, maxmem=room, dklen=32)


def make(password: str) -> str:
    salt = secrets.token_bytes(16)
    value = _scrypt(password, salt, COST, BLOCK, LANES)
    return f"scrypt${COST}${BLOCK}${LANES}${salt.hex()}${value.hex()}"


def matches(password: str, stored: str) -> bool:
    _, cost, block, lanes, salt, value = stored.split("$")
    found = _scrypt(password, bytes.fromhex(salt), int(cost), int(block), int(lanes))
    return hmac.compare_digest(found, bytes.fromhex(value))
