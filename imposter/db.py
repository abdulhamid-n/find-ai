"""SQLite layer. All SQL lives here. Callers use typed helpers."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS room (
    id TEXT PRIMARY KEY,
    host_user_id INTEGER NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('group','solo')),
    group_chat_id INTEGER,
    invite_token TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open','playing','closed')),
    rounds_per_game INTEGER NOT NULL DEFAULT 3,
    theme TEXT NOT NULL DEFAULT 'light',
    created_at INTEGER NOT NULL,
    last_activity_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS player (
    room_id TEXT NOT NULL REFERENCES room(id),
    user_id INTEGER NOT NULL,
    display_name TEXT NOT NULL,
    joined_at INTEGER NOT NULL,
    left_at INTEGER,
    PRIMARY KEY (room_id, user_id)
);

CREATE TABLE IF NOT EXISTS game (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    room_id TEXT NOT NULL REFERENCES room(id),
    status TEXT NOT NULL
        CHECK (status IN ('in_progress','completed','abandoned')),
    ai_slot INTEGER NOT NULL,
    current_phase TEXT NOT NULL,
    current_round INTEGER NOT NULL DEFAULT 1,
    rounds_per_game INTEGER NOT NULL DEFAULT 3,
    phase_started_at INTEGER NOT NULL,
    started_at INTEGER NOT NULL,
    completed_at INTEGER
);

CREATE TABLE IF NOT EXISTS slot (
    game_id INTEGER NOT NULL REFERENCES game(id),
    slot_index INTEGER NOT NULL,
    user_id INTEGER,
    fake_name TEXT NOT NULL,
    kicked INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (game_id, slot_index)
);

CREATE TABLE IF NOT EXISTS round (
    game_id INTEGER NOT NULL REFERENCES game(id),
    round_number INTEGER NOT NULL CHECK (round_number BETWEEN 1 AND 20),
    question TEXT NOT NULL,
    started_at INTEGER NOT NULL,
    revealed_at INTEGER,
    PRIMARY KEY (game_id, round_number)
);

CREATE TABLE IF NOT EXISTS answer (
    game_id INTEGER NOT NULL,
    round_number INTEGER NOT NULL,
    slot_index INTEGER NOT NULL,
    body TEXT NOT NULL,
    submitted_at INTEGER NOT NULL,
    is_ai INTEGER NOT NULL CHECK (is_ai IN (0,1)),
    PRIMARY KEY (game_id, round_number, slot_index),
    FOREIGN KEY (game_id, round_number) REFERENCES round(game_id, round_number),
    FOREIGN KEY (game_id, slot_index) REFERENCES slot(game_id, slot_index)
);

CREATE TABLE IF NOT EXISTS vote (
    game_id INTEGER NOT NULL,
    voter_user_id INTEGER NOT NULL,
    round_number INTEGER NOT NULL,
    target_slot INTEGER NOT NULL,
    cast_at INTEGER NOT NULL,
    correct INTEGER NOT NULL CHECK (correct IN (0,1)),
    PRIMARY KEY (game_id, voter_user_id, round_number),
    FOREIGN KEY (game_id) REFERENCES game(id)
);

CREATE TABLE IF NOT EXISTS score (
    room_id TEXT NOT NULL REFERENCES room(id),
    user_id INTEGER NOT NULL,
    points INTEGER NOT NULL DEFAULT 0,
    games INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (room_id, user_id)
);

CREATE INDEX IF NOT EXISTS idx_room_invite_token ON room(invite_token);
CREATE INDEX IF NOT EXISTS idx_room_status ON room(status);
CREATE INDEX IF NOT EXISTS idx_game_room_status ON game(room_id, status);
CREATE INDEX IF NOT EXISTS idx_player_user_id ON player(user_id);
"""


# NOTE on bool columns: SQLite stores booleans as INTEGER (0/1). Row-to-dataclass
# helpers added in later tasks must explicitly cast with bool(row["col"]) so the
# dataclass fields (Slot.kicked, Answer.is_ai, Vote.correct) hold real bools,
# not ints that happen to be truthy.


@dataclass(frozen=True)
class Room:
    id: str
    host_user_id: int
    mode: str
    group_chat_id: Optional[int]
    invite_token: str
    status: str
    rounds_per_game: int
    theme: str
    created_at: int
    last_activity_at: int


@dataclass(frozen=True)
class Player:
    room_id: str
    user_id: int
    display_name: str
    joined_at: int
    left_at: Optional[int]


@dataclass(frozen=True)
class Game:
    id: int
    room_id: str
    status: str
    ai_slot: int
    current_phase: str
    current_round: int
    rounds_per_game: int
    phase_started_at: int
    started_at: int
    completed_at: Optional[int]


@dataclass(frozen=True)
class Slot:
    game_id: int
    slot_index: int
    user_id: Optional[int]
    fake_name: str
    kicked: bool


@dataclass(frozen=True)
class Round:
    game_id: int
    round_number: int
    question: str
    started_at: int
    revealed_at: Optional[int]


@dataclass(frozen=True)
class Answer:
    game_id: int
    round_number: int
    slot_index: int
    body: str
    submitted_at: int
    is_ai: bool


@dataclass(frozen=True)
class Vote:
    game_id: int
    voter_user_id: int
    round_number: int
    target_slot: int
    cast_at: int
    correct: bool


@dataclass(frozen=True)
class Score:
    room_id: str
    user_id: int
    points: int
    games: int


async def connect(path: str) -> aiosqlite.Connection:
    conn = await aiosqlite.connect(path)
    await conn.execute("PRAGMA foreign_keys = ON")
    await conn.execute("PRAGMA journal_mode = WAL")
    conn.row_factory = aiosqlite.Row
    return conn


async def init_schema(conn: aiosqlite.Connection) -> None:
    await conn.executescript(SCHEMA)
    await _migrate_per_round_voting(conn)
    await conn.commit()


async def _migrate_per_round_voting(conn: aiosqlite.Connection) -> None:
    """Idempotent migration for the per-round voting + configurable rounds
    schema change. Adds rounds_per_game to room/game and rebuilds vote
    with a (game_id, voter_user_id, round_number) PK.

    Beta-grade: drops + recreates the vote table on schema mismatch
    (existing votes are dev test data, not production)."""
    async def _columns(table: str) -> set[str]:
        cur = await conn.execute(f"PRAGMA table_info({table})")
        return {r[1] for r in await cur.fetchall()}

    room_cols = await _columns("room")
    if "rounds_per_game" not in room_cols:
        await conn.execute(
            "ALTER TABLE room ADD COLUMN rounds_per_game INTEGER NOT NULL DEFAULT 3"
        )
    if "theme" not in room_cols:
        await conn.execute(
            "ALTER TABLE room ADD COLUMN theme TEXT NOT NULL DEFAULT 'light'"
        )

    game_cols = await _columns("game")
    if "rounds_per_game" not in game_cols:
        await conn.execute(
            "ALTER TABLE game ADD COLUMN rounds_per_game INTEGER NOT NULL DEFAULT 3"
        )

    vote_cols = await _columns("vote")
    if "round_number" not in vote_cols:
        await conn.execute("DROP TABLE IF EXISTS vote")
        await conn.executescript("""
            CREATE TABLE vote (
                game_id INTEGER NOT NULL,
                voter_user_id INTEGER NOT NULL,
                round_number INTEGER NOT NULL,
                target_slot INTEGER NOT NULL,
                cast_at INTEGER NOT NULL,
                correct INTEGER NOT NULL CHECK (correct IN (0,1)),
                PRIMARY KEY (game_id, voter_user_id, round_number),
                FOREIGN KEY (game_id) REFERENCES game(id)
            );
        """)


# ---------- Room ----------

async def insert_room(
    conn: aiosqlite.Connection,
    *,
    room_id: str,
    host_user_id: int,
    mode: str,
    group_chat_id: Optional[int],
    invite_token: str,
    created_at: int,
) -> None:
    await conn.execute(
        "INSERT INTO room (id, host_user_id, mode, group_chat_id, invite_token,"
        " status, created_at, last_activity_at)"
        " VALUES (?, ?, ?, ?, ?, 'open', ?, ?)",
        (room_id, host_user_id, mode, group_chat_id, invite_token, created_at, created_at),
    )
    await conn.commit()


def _row_to_room(row) -> Optional[Room]:
    if row is None:
        return None
    return Room(
        id=row["id"],
        host_user_id=row["host_user_id"],
        mode=row["mode"],
        group_chat_id=row["group_chat_id"],
        invite_token=row["invite_token"],
        status=row["status"],
        rounds_per_game=row["rounds_per_game"],
        theme=row["theme"],
        created_at=row["created_at"],
        last_activity_at=row["last_activity_at"],
    )


async def set_room_rounds(
    conn: aiosqlite.Connection, room_id: str, rounds: int
) -> None:
    await conn.execute(
        "UPDATE room SET rounds_per_game = ? WHERE id = ?", (rounds, room_id),
    )
    await conn.commit()


async def set_room_theme(
    conn: aiosqlite.Connection, room_id: str, theme: str
) -> None:
    await conn.execute(
        "UPDATE room SET theme = ? WHERE id = ?", (theme, room_id),
    )
    await conn.commit()


async def get_room(conn: aiosqlite.Connection, room_id: str) -> Optional[Room]:
    cur = await conn.execute("SELECT * FROM room WHERE id = ?", (room_id,))
    return _row_to_room(await cur.fetchone())


async def get_room_by_token(conn: aiosqlite.Connection, invite_token: str) -> Optional[Room]:
    cur = await conn.execute(
        "SELECT * FROM room WHERE invite_token = ?", (invite_token,)
    )
    return _row_to_room(await cur.fetchone())


async def set_room_status(conn: aiosqlite.Connection, room_id: str, status: str) -> None:
    await conn.execute("UPDATE room SET status = ? WHERE id = ?", (status, room_id))
    await conn.commit()


async def touch_room(conn: aiosqlite.Connection, room_id: str, now: int) -> None:
    await conn.execute(
        "UPDATE room SET last_activity_at = ? WHERE id = ?", (now, room_id)
    )
    await conn.commit()


# ---------- Player ----------

async def insert_player(
    conn: aiosqlite.Connection,
    *,
    room_id: str,
    user_id: int,
    display_name: str,
    joined_at: int,
) -> None:
    """Insert a player or rejoin an existing one.

    UPSERT semantics: if the (room_id, user_id) row already exists with
    `left_at` set (e.g. they were marked left after the bot blocked them
    or after a transient delivery failure that's since recovered), this
    clears `left_at` and refreshes `joined_at`/`display_name`. That gives
    callers a real rejoin path. The previous INSERT OR IGNORE silently
    discarded such re-joins, leaving the player permanently absent.
    """
    await conn.execute(
        "INSERT INTO player (room_id, user_id, display_name, joined_at, left_at)"
        " VALUES (?, ?, ?, ?, NULL)"
        " ON CONFLICT(room_id, user_id) DO UPDATE SET"
        "   left_at = NULL,"
        "   joined_at = excluded.joined_at,"
        "   display_name = excluded.display_name",
        (room_id, user_id, display_name, joined_at),
    )
    await conn.commit()


async def get_players(conn: aiosqlite.Connection, room_id: str) -> list[Player]:
    cur = await conn.execute(
        "SELECT * FROM player WHERE room_id = ? AND left_at IS NULL"
        " ORDER BY joined_at",
        (room_id,),
    )
    rows = await cur.fetchall()
    return [
        Player(
            room_id=r["room_id"],
            user_id=r["user_id"],
            display_name=r["display_name"],
            joined_at=r["joined_at"],
            left_at=r["left_at"],
        )
        for r in rows
    ]


async def mark_player_left(conn: aiosqlite.Connection, room_id: str, user_id: int, now: int) -> None:
    await conn.execute(
        "UPDATE player SET left_at = ? WHERE room_id = ? AND user_id = ?",
        (now, room_id, user_id),
    )
    await conn.commit()


async def find_open_room_for_user(conn: aiosqlite.Connection, user_id: int) -> Optional[str]:
    cur = await conn.execute(
        "SELECT p.room_id FROM player p JOIN room r ON p.room_id = r.id"
        " WHERE p.user_id = ? AND p.left_at IS NULL"
        " AND r.status IN ('open','playing') LIMIT 1",
        (user_id,),
    )
    row = await cur.fetchone()
    return row["room_id"] if row else None


async def count_players_in_room(conn: aiosqlite.Connection, room_id: str) -> int:
    cur = await conn.execute(
        "SELECT COUNT(*) AS c FROM player WHERE room_id = ? AND left_at IS NULL",
        (room_id,),
    )
    row = await cur.fetchone()
    return int(row["c"])


async def get_questions_used_in_room(
    conn: aiosqlite.Connection, room_id: str, last_n_games: int = 8
) -> list[str]:
    """Return DISTINCT questions used in the most recent `last_n_games` games
    in this room. Used by begin_game to avoid showing the same questions in
    consecutive games. With an 8-game window and 3 questions per game,
    excludes up to ~24 questions — comfortably below the 45-question bank.
    """
    cur = await conn.execute(
        "SELECT DISTINCT r.question FROM round r"
        " WHERE r.game_id IN ("
        "   SELECT id FROM game WHERE room_id = ? ORDER BY id DESC LIMIT ?"
        " )",
        (room_id, last_n_games),
    )
    rows = await cur.fetchall()
    return [r["question"] for r in rows]


async def list_open_rooms(conn: aiosqlite.Connection) -> list[Room]:
    """Return all rooms in `open` status. Used by the idle-room watchdog,
    which applies a per-room threshold based on player count."""
    cur = await conn.execute("SELECT * FROM room WHERE status = 'open'")
    rows = await cur.fetchall()
    return [_row_to_room(r) for r in rows if _row_to_room(r) is not None]


# ---------- Game ----------

async def insert_game(
    conn: aiosqlite.Connection,
    *,
    room_id: str,
    ai_slot: int,
    current_phase: str,
    rounds_per_game: int,
    now: int,
) -> int:
    cur = await conn.execute(
        "INSERT INTO game (room_id, status, ai_slot, current_phase, current_round,"
        " rounds_per_game, phase_started_at, started_at)"
        " VALUES (?, 'in_progress', ?, ?, 1, ?, ?, ?)",
        (room_id, ai_slot, current_phase, rounds_per_game, now, now),
    )
    await conn.commit()
    return int(cur.lastrowid)


def _row_to_game(row) -> Optional[Game]:
    if row is None:
        return None
    return Game(
        id=row["id"],
        room_id=row["room_id"],
        status=row["status"],
        ai_slot=row["ai_slot"],
        current_phase=row["current_phase"],
        current_round=row["current_round"],
        rounds_per_game=row["rounds_per_game"],
        phase_started_at=row["phase_started_at"],
        started_at=row["started_at"],
        completed_at=row["completed_at"],
    )


async def get_game(conn: aiosqlite.Connection, game_id: int) -> Optional[Game]:
    cur = await conn.execute("SELECT * FROM game WHERE id = ?", (game_id,))
    return _row_to_game(await cur.fetchone())


async def get_active_game_for_room(conn: aiosqlite.Connection, room_id: str) -> Optional[Game]:
    cur = await conn.execute(
        "SELECT * FROM game WHERE room_id = ? AND status = 'in_progress'"
        " ORDER BY id DESC LIMIT 1",
        (room_id,),
    )
    return _row_to_game(await cur.fetchone())


async def get_in_progress_games(conn: aiosqlite.Connection) -> list[Game]:
    cur = await conn.execute(
        "SELECT * FROM game WHERE status = 'in_progress' ORDER BY id"
    )
    rows = await cur.fetchall()
    return [_row_to_game(r) for r in rows]


async def update_game_phase(
    conn: aiosqlite.Connection,
    *,
    game_id: int,
    phase: str,
    round_number: int,
    phase_started_at: int,
) -> None:
    await conn.execute(
        "UPDATE game SET current_phase=?, current_round=?, phase_started_at=?"
        " WHERE id=?",
        (phase, round_number, phase_started_at, game_id),
    )
    await conn.commit()


async def set_game_status(conn: aiosqlite.Connection, game_id: int, status: str, completed_at: Optional[int]) -> None:
    await conn.execute(
        "UPDATE game SET status=?, completed_at=? WHERE id=?",
        (status, completed_at, game_id),
    )
    await conn.commit()


# ---------- Slot ----------

async def insert_slots(conn: aiosqlite.Connection, *, game_id: int, slots: list[tuple[int, Optional[int], str]]) -> None:
    # slots: [(slot_index, user_id_or_None, fake_name)]
    await conn.executemany(
        "INSERT INTO slot (game_id, slot_index, user_id, fake_name) VALUES (?, ?, ?, ?)",
        [(game_id, i, uid, name) for i, uid, name in slots],
    )
    await conn.commit()


async def get_slots(conn: aiosqlite.Connection, game_id: int) -> list[Slot]:
    cur = await conn.execute(
        "SELECT * FROM slot WHERE game_id = ? ORDER BY slot_index", (game_id,)
    )
    rows = await cur.fetchall()
    return [
        Slot(
            game_id=r["game_id"],
            slot_index=r["slot_index"],
            user_id=r["user_id"],
            fake_name=r["fake_name"],
            kicked=bool(r["kicked"]),
        )
        for r in rows
    ]


async def mark_slot_kicked(conn: aiosqlite.Connection, game_id: int, slot_index: int) -> None:
    await conn.execute(
        "UPDATE slot SET kicked = 1 WHERE game_id = ? AND slot_index = ?",
        (game_id, slot_index),
    )
    await conn.commit()


# ---------- Round ----------

async def insert_rounds(conn: aiosqlite.Connection, *, game_id: int, questions: list[str], now: int) -> None:
    await conn.executemany(
        "INSERT INTO round (game_id, round_number, question, started_at) VALUES (?, ?, ?, ?)",
        [(game_id, i + 1, q, now) for i, q in enumerate(questions)],
    )
    await conn.commit()


async def get_rounds(conn: aiosqlite.Connection, game_id: int) -> list[Round]:
    cur = await conn.execute(
        "SELECT * FROM round WHERE game_id = ? ORDER BY round_number", (game_id,)
    )
    rows = await cur.fetchall()
    return [
        Round(
            game_id=r["game_id"],
            round_number=r["round_number"],
            question=r["question"],
            started_at=r["started_at"],
            revealed_at=r["revealed_at"],
        )
        for r in rows
    ]


async def mark_round_revealed(conn: aiosqlite.Connection, game_id: int, round_number: int, now: int) -> None:
    await conn.execute(
        "UPDATE round SET revealed_at = ? WHERE game_id = ? AND round_number = ?",
        (now, game_id, round_number),
    )
    await conn.commit()


# ---------- Answer ----------

async def insert_answer(
    conn: aiosqlite.Connection,
    *,
    game_id: int,
    round_number: int,
    slot_index: int,
    body: str,
    is_ai: bool,
    now: int,
) -> None:
    await conn.execute(
        "INSERT INTO answer (game_id, round_number, slot_index, body, submitted_at, is_ai)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (game_id, round_number, slot_index, body, now, 1 if is_ai else 0),
    )
    await conn.commit()


async def get_answers_for_round(conn: aiosqlite.Connection, game_id: int, round_number: int) -> list[Answer]:
    cur = await conn.execute(
        "SELECT * FROM answer WHERE game_id = ? AND round_number = ?"
        " ORDER BY slot_index",
        (game_id, round_number),
    )
    rows = await cur.fetchall()
    return [
        Answer(
            game_id=r["game_id"],
            round_number=r["round_number"],
            slot_index=r["slot_index"],
            body=r["body"],
            submitted_at=r["submitted_at"],
            is_ai=bool(r["is_ai"]),
        )
        for r in rows
    ]


async def get_all_answers_for_game(conn: aiosqlite.Connection, game_id: int) -> list[Answer]:
    cur = await conn.execute(
        "SELECT * FROM answer WHERE game_id = ? ORDER BY round_number, slot_index",
        (game_id,),
    )
    rows = await cur.fetchall()
    return [
        Answer(
            game_id=r["game_id"],
            round_number=r["round_number"],
            slot_index=r["slot_index"],
            body=r["body"],
            submitted_at=r["submitted_at"],
            is_ai=bool(r["is_ai"]),
        )
        for r in rows
    ]


# ---------- Vote ----------

async def insert_vote(
    conn: aiosqlite.Connection,
    *,
    game_id: int,
    voter_user_id: int,
    round_number: int,
    target_slot: int,
    now: int,
    correct: bool,
) -> None:
    await conn.execute(
        "INSERT OR REPLACE INTO vote"
        " (game_id, voter_user_id, round_number, target_slot, cast_at, correct)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (game_id, voter_user_id, round_number, target_slot, now, 1 if correct else 0),
    )
    await conn.commit()


def _row_to_vote(r) -> Vote:
    return Vote(
        game_id=r["game_id"],
        voter_user_id=r["voter_user_id"],
        round_number=r["round_number"],
        target_slot=r["target_slot"],
        cast_at=r["cast_at"],
        correct=bool(r["correct"]),
    )


async def get_votes_for_game(conn: aiosqlite.Connection, game_id: int) -> list[Vote]:
    cur = await conn.execute("SELECT * FROM vote WHERE game_id = ?", (game_id,))
    rows = await cur.fetchall()
    return [_row_to_vote(r) for r in rows]


async def get_votes_for_round(
    conn: aiosqlite.Connection, game_id: int, round_number: int
) -> list[Vote]:
    cur = await conn.execute(
        "SELECT * FROM vote WHERE game_id = ? AND round_number = ?",
        (game_id, round_number),
    )
    rows = await cur.fetchall()
    return [_row_to_vote(r) for r in rows]


# ---------- Score ----------

async def upsert_score(conn: aiosqlite.Connection, *, room_id: str, user_id: int, add_points: int, add_games: int) -> None:
    await conn.execute(
        "INSERT INTO score (room_id, user_id, points, games) VALUES (?, ?, ?, ?)"
        " ON CONFLICT(room_id, user_id) DO UPDATE SET"
        "   points = points + excluded.points,"
        "   games = games + excluded.games",
        (room_id, user_id, add_points, add_games),
    )
    await conn.commit()


async def get_score_rows(conn: aiosqlite.Connection, room_id: str) -> list[tuple[int, int, int, str]]:
    cur = await conn.execute(
        "SELECT s.user_id, s.points, s.games, p.display_name"
        " FROM score s JOIN player p"
        "   ON p.room_id = s.room_id AND p.user_id = s.user_id"
        " WHERE s.room_id = ?"
        " ORDER BY s.points DESC, s.games ASC, p.display_name ASC",
        (room_id,),
    )
    rows = await cur.fetchall()
    return [(r["user_id"], r["points"], r["games"], r["display_name"]) for r in rows]
