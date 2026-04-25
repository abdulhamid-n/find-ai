import pytest

from imposter import db, scoring


@pytest.fixture
async def conn_with_room_and_game():
    conn = await db.connect(":memory:")
    await db.init_schema(conn)
    now = 1_700_000_000
    await db.insert_room(
        conn, room_id="r1", host_user_id=1, mode="solo", group_chat_id=None,
        invite_token="tok", created_at=now,
    )
    for uid, name in ((1, "Host"), (2, "Ali"), (3, "Bo"), (4, "Zo")):
        await db.insert_player(conn, room_id="r1", user_id=uid, display_name=name, joined_at=now)
    game_id = await db.insert_game(
        conn, room_id="r1", ai_slot=2, current_phase="voting",
        rounds_per_game=3, now=now,
    )
    await db.insert_slots(conn, game_id=game_id, slots=[
        (0, 1, "A"), (1, 2, "B"), (2, None, "C_AI"), (3, 3, "D"), (4, 4, "E"),
    ])
    yield conn, game_id
    await conn.close()


async def test_settle_game_credits_correct_voters(conn_with_room_and_game):
    conn, game_id = conn_with_room_and_game
    # Users 1 and 3 vote for slot 2 (correct — that's the AI slot).
    # Users 2 and 4 vote for slot 0 (wrong). Single-round game for the test.
    await db.insert_vote(conn, game_id=game_id, voter_user_id=1, round_number=1, target_slot=2, now=0, correct=True)
    await db.insert_vote(conn, game_id=game_id, voter_user_id=2, round_number=1, target_slot=0, now=0, correct=False)
    await db.insert_vote(conn, game_id=game_id, voter_user_id=3, round_number=1, target_slot=2, now=0, correct=True)
    await db.insert_vote(conn, game_id=game_id, voter_user_id=4, round_number=1, target_slot=0, now=0, correct=False)
    result = await scoring.settle_game(conn, game_id=game_id)
    assert result.ai_slot == 2
    assert {(v.voter_user_id, v.correct) for v in result.votes} == {
        (1, True), (2, False), (3, True), (4, False),
    }
    # Score rows updated.
    lb = await scoring.get_leaderboard(conn, room_id="r1")
    points_by_user = {u: p for u, p, _g, _n in lb}
    assert points_by_user[1] == 1
    assert points_by_user[3] == 1
    assert points_by_user.get(2, 0) == 0
    assert points_by_user.get(4, 0) == 0
