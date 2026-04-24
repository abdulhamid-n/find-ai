import pytest

from imposter import ai, db, game


class _CollectingSink:
    def __init__(self):
        self.events: list = []

    async def __call__(self, ev):
        self.events.append(ev)


class _StubLLM:
    async def generate_answer(self, prompt):  # noqa: ARG002
        return "stub answer"


@pytest.fixture
async def engine():
    conn = await db.connect(":memory:")
    await db.init_schema(conn)
    sink = _CollectingSink()
    eng = game.GameEngine(conn=conn, llm=_StubLLM(), emit=sink)
    yield eng, sink
    await conn.close()


async def test_create_solo_room_returns_room_and_token(engine):
    eng, sink = engine
    room = await eng.create_room(host_user_id=42, mode="solo", host_display_name="Jasur")
    assert room.mode == "solo"
    assert room.host_user_id == 42
    assert room.status == "open"
    assert room.invite_token  # non-empty
    # Host is auto-added as a player.
    players = await db.get_players(eng.conn, room.id)
    assert [p.user_id for p in players] == [42]
    # Lobby broadcast emitted to the host.
    assert any(isinstance(e, game.BroadcastLobby) for e in sink.events)


async def test_create_group_room_stores_chat_id(engine):
    eng, _ = engine
    room = await eng.create_room(
        host_user_id=9, mode="group", host_display_name="Ali", group_chat_id=-100123
    )
    assert room.mode == "group"
    assert room.group_chat_id == -100123


async def test_join_room_by_token_adds_player(engine):
    eng, sink = engine
    room = await eng.create_room(host_user_id=1, mode="solo", host_display_name="Host")
    sink.events.clear()
    await eng.join_room_by_token(
        invite_token=room.invite_token, user_id=2, display_name="Ali"
    )
    players = await db.get_players(eng.conn, room.id)
    assert {p.user_id for p in players} == {1, 2}
    # Announces the join.
    assert any(isinstance(e, game.BroadcastLobby) for e in sink.events)


async def test_join_room_by_unknown_token_raises(engine):
    eng, _ = engine
    with pytest.raises(game.UnknownRoom):
        await eng.join_room_by_token(
            invite_token="nope", user_id=3, display_name="X"
        )


async def test_double_join_is_idempotent(engine):
    eng, _ = engine
    room = await eng.create_room(host_user_id=1, mode="solo", host_display_name="H")
    await eng.join_room_by_token(
        invite_token=room.invite_token, user_id=2, display_name="A"
    )
    # Join again — should not raise, should not duplicate.
    await eng.join_room_by_token(
        invite_token=room.invite_token, user_id=2, display_name="A"
    )
    players = await db.get_players(eng.conn, room.id)
    assert sum(1 for p in players if p.user_id == 2) == 1


async def test_user_already_in_another_room_rejected(engine):
    eng, _ = engine
    a = await eng.create_room(host_user_id=1, mode="solo", host_display_name="A")
    b = await eng.create_room(host_user_id=2, mode="solo", host_display_name="B")
    await eng.join_room_by_token(invite_token=a.invite_token, user_id=5, display_name="X")
    with pytest.raises(game.AlreadyInRoom):
        await eng.join_room_by_token(invite_token=b.invite_token, user_id=5, display_name="X")


async def test_close_room_marks_closed_and_broadcasts(engine):
    eng, sink = engine
    room = await eng.create_room(host_user_id=1, mode="solo", host_display_name="H")
    sink.events.clear()
    await eng.close_room(room_id=room.id, reason="host ended it")
    reloaded = await db.get_room(eng.conn, room.id)
    assert reloaded.status == "closed"
    assert any(isinstance(e, game.BroadcastRoomClosed) for e in sink.events)
