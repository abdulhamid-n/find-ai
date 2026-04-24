"""Vote tallying + leaderboard rendering."""
from __future__ import annotations

from dataclasses import dataclass

from imposter import db


@dataclass(frozen=True)
class Settlement:
    game_id: int
    ai_slot: int
    ai_fake_name: str
    votes: list[db.Vote]
    correct_voter_names: list[str]
    wrong_voter_names: list[str]
    leaderboard_lines: list[str]


async def settle_game(conn, *, game_id: int) -> Settlement:
    g = await db.get_game(conn, game_id)
    assert g is not None
    slots = await db.get_slots(conn, game_id)
    slot_name = {s.slot_index: s.fake_name for s in slots}
    votes = await db.get_votes_for_game(conn, game_id)

    # Build display-name lookup for voters.
    players = await db.get_players(conn, g.room_id)
    name_by_user = {p.user_id: p.display_name for p in players}

    correct_voters: list[str] = []
    wrong_voters: list[str] = []
    for v in votes:
        who = name_by_user.get(v.voter_user_id, f"user{v.voter_user_id}")
        if v.correct:
            correct_voters.append(who)
        else:
            wrong_voters.append(who)

    # Upsert scores: +1 per correct vote, +1 game for every human who voted.
    voters_in_game = {v.voter_user_id for v in votes}
    for uid in voters_in_game:
        points = sum(1 for v in votes if v.voter_user_id == uid and v.correct)
        await db.upsert_score(
            conn, room_id=g.room_id, user_id=uid, add_points=points, add_games=1,
        )

    leaderboard_lines = await render_leaderboard(conn, room_id=g.room_id)

    return Settlement(
        game_id=game_id,
        ai_slot=g.ai_slot,
        ai_fake_name=slot_name[g.ai_slot],
        votes=votes,
        correct_voter_names=correct_voters,
        wrong_voter_names=wrong_voters,
        leaderboard_lines=leaderboard_lines,
    )


async def render_leaderboard(conn, *, room_id: str) -> list[str]:
    rows = await db.get_score_rows(conn, room_id)
    lines = []
    for i, (_uid, points, games, name) in enumerate(rows, 1):
        lines.append(f"{i}. {name} — {points} ({games} games)")
    return lines


async def get_leaderboard(conn, *, room_id: str):
    """Return (user_id, points, games, display_name) rows, ordered."""
    return await db.get_score_rows(conn, room_id)
