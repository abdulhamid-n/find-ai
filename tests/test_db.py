"""Schema round-trip and basic CRUD helpers."""
import time

import pytest

from imposter import db


@pytest.fixture
async def conn():
    c = await db.connect(":memory:")
    await db.init_schema(c)
    yield c
    await c.close()


async def test_schema_creates_all_tables(conn):
    cur = await conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
    )
    names = {row[0] for row in await cur.fetchall()}
    assert {"room", "player", "game", "slot", "round", "answer", "vote", "score"} <= names


async def test_insert_and_read_room(conn):
    now = int(time.time())
    await db.insert_room(
        conn,
        room_id="r1",
        host_user_id=42,
        mode="solo",
        group_chat_id=None,
        invite_token="tok1",
        created_at=now,
    )
    room = await db.get_room(conn, "r1")
    assert room is not None
    assert room.id == "r1"
    assert room.host_user_id == 42
    assert room.mode == "solo"
    assert room.status == "open"
    assert room.invite_token == "tok1"


async def test_get_room_by_token(conn):
    now = int(time.time())
    await db.insert_room(
        conn,
        room_id="r2",
        host_user_id=7,
        mode="group",
        group_chat_id=-1001,
        invite_token="tok2",
        created_at=now,
    )
    room = await db.get_room_by_token(conn, "tok2")
    assert room is not None
    assert room.id == "r2"
    assert room.group_chat_id == -1001
