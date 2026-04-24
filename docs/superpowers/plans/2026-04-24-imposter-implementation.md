# Imposter Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the Imposter Telegram bot end-to-end per the 2026-04-24 design spec — a multiplayer Turing-test party game with hybrid group/solo-mode rooms, 3-round accumulate-then-vote structure, Claude-Haiku-powered AI that blends with the humans playing.

**Architecture:** Single Python process on a small VPS, using `python-telegram-bot` with long-polling. State in a single SQLite file. AI generation via `anthropic` client, behind a Protocol so the model is swappable. Strict module isolation: `handlers.py` knows Telegram, `game.py` knows rules (no Telegram), `db.py` knows SQL. Tests use in-memory SQLite, a stub `LLMAdapter`, and a test event sink — no real Telegram and no real Anthropic API calls in unit tests.

**Tech Stack:** Python 3.12, `python-telegram-bot==21.*`, `anthropic>=0.40`, `aiosqlite` (or stdlib `sqlite3` via `asyncio.to_thread`), `pytest`, `pytest-asyncio`.

---

## Task summary

1. Project scaffolding and test harness
2. Database layer (`db.py` + schema)
3. Cultural name generator (`content/names.py`)
4. AI persona pool (`content/persona.py`)
5. Question bank loader + seed bank (`content/questions.py` + `data/questions.json`)
6. AI adapter (`ai.py`)
7. Game types and events (`game.py` — types only)
8. Room + player management (`game.py` — part 1)
9. Game start: slot assignment, question selection, first phase (`game.py` — part 2)
10. Answer submission + AI generation trigger (`game.py` — part 3)
11. Phase state machine + timers + drop handling (`game.py` — part 4)
12. Voting + scoring settlement (`game.py` part 5 + `scoring.py`)
13. Crash recovery on bot startup
14. Config + entry point (`config.py` + `bot.py`)
15. Telegram handlers — commands (`handlers.py` — part 1)
16. Telegram handlers — DM text + vote callbacks + event translation (`handlers.py` — part 2)
17. Question bank generator script (`scripts/generate_questions.py`)
18. Deployment files + README updates

---

## Task 1: Project scaffolding and test harness

**Files:**
- Create: `pyproject.toml`
- Create: `requirements.txt`
- Create: `.gitignore`
- Create: `imposter/__init__.py` (empty)
- Create: `imposter/config.py` (stub, expanded in Task 14)
- Create: `tests/__init__.py` (empty)
- Create: `tests/test_scaffolding.py`

- [ ] **Step 1: Write the scaffolding test**

`tests/test_scaffolding.py`:

```python
"""Smoke test: package imports, pytest-asyncio works."""
import pytest


def test_package_imports():
    import imposter  # noqa: F401


@pytest.mark.asyncio
async def test_async_test_harness():
    import asyncio

    await asyncio.sleep(0)
    assert True
```

- [ ] **Step 2: Create `pyproject.toml`**

```toml
[project]
name = "imposter"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = [
    "python-telegram-bot>=21.0,<22.0",
    "anthropic>=0.40",
]

[project.optional-dependencies]
dev = [
    "pytest>=8.0",
    "pytest-asyncio>=0.23",
]

[tool.pytest.ini_options]
asyncio_mode = "auto"
testpaths = ["tests"]
```

- [ ] **Step 3: Create `requirements.txt`** (mirror of deps for VPS deploy where `uv`/`pip install -e .` isn't available)

```
python-telegram-bot>=21.0,<22.0
anthropic>=0.40
pytest>=8.0
pytest-asyncio>=0.23
```

- [ ] **Step 4: Create `.gitignore`**

```
__pycache__/
*.pyc
.venv/
venv/
*.db
*.db-shm
*.db-wal
.env
.pytest_cache/
```

- [ ] **Step 5: Create empty files**

```bash
touch imposter/__init__.py tests/__init__.py
```

- [ ] **Step 6: Create stub `imposter/config.py`**

```python
"""Configuration constants. Expanded in Task 14."""
```

- [ ] **Step 7: Install dev dependencies**

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
```

Expected: no errors.

- [ ] **Step 8: Run tests — expect PASS**

```bash
pytest -v
```

Expected: 2 passing.

- [ ] **Step 9: Commit**

```bash
git add pyproject.toml requirements.txt .gitignore imposter/ tests/
git commit -m "Scaffold imposter package and test harness"
```

---

## Task 2: Database layer (`db.py` + schema)

**Files:**
- Create: `imposter/db.py`
- Create: `tests/test_db.py`

- [ ] **Step 1: Write the failing test**

`tests/test_db.py`:

```python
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
```

- [ ] **Step 2: Run test — expect FAIL** (`ModuleNotFoundError` or similar)

```bash
pytest tests/test_db.py -v
```

- [ ] **Step 3: Add `aiosqlite` dependency**

Edit `pyproject.toml` `dependencies`:
```toml
dependencies = [
    "python-telegram-bot>=21.0,<22.0",
    "anthropic>=0.40",
    "aiosqlite>=0.20",
]
```

Also add to `requirements.txt`: `aiosqlite>=0.20`

Reinstall: `pip install -e '.[dev]'`

- [ ] **Step 4: Implement `imposter/db.py`**

```python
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
    round_number INTEGER NOT NULL CHECK (round_number BETWEEN 1 AND 3),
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
    target_slot INTEGER NOT NULL,
    cast_at INTEGER NOT NULL,
    correct INTEGER NOT NULL CHECK (correct IN (0,1)),
    PRIMARY KEY (game_id, voter_user_id),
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


@dataclass(frozen=True)
class Room:
    id: str
    host_user_id: int
    mode: str
    group_chat_id: Optional[int]
    invite_token: str
    status: str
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
    target_slot: int
    cast_at: int
    correct: bool


async def connect(path: str) -> aiosqlite.Connection:
    conn = await aiosqlite.connect(path)
    await conn.execute("PRAGMA foreign_keys = ON")
    await conn.execute("PRAGMA journal_mode = WAL")
    conn.row_factory = aiosqlite.Row
    return conn


async def init_schema(conn: aiosqlite.Connection) -> None:
    await conn.executescript(SCHEMA)
    await conn.commit()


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
        created_at=row["created_at"],
        last_activity_at=row["last_activity_at"],
    )


async def get_room(conn, room_id: str) -> Optional[Room]:
    cur = await conn.execute("SELECT * FROM room WHERE id = ?", (room_id,))
    return _row_to_room(await cur.fetchone())


async def get_room_by_token(conn, invite_token: str) -> Optional[Room]:
    cur = await conn.execute(
        "SELECT * FROM room WHERE invite_token = ?", (invite_token,)
    )
    return _row_to_room(await cur.fetchone())


async def set_room_status(conn, room_id: str, status: str) -> None:
    await conn.execute("UPDATE room SET status = ? WHERE id = ?", (status, room_id))
    await conn.commit()


async def touch_room(conn, room_id: str, now: int) -> None:
    await conn.execute(
        "UPDATE room SET last_activity_at = ? WHERE id = ?", (now, room_id)
    )
    await conn.commit()


# ---------- Player ----------

async def insert_player(
    conn,
    *,
    room_id: str,
    user_id: int,
    display_name: str,
    joined_at: int,
) -> None:
    await conn.execute(
        "INSERT OR IGNORE INTO player (room_id, user_id, display_name, joined_at)"
        " VALUES (?, ?, ?, ?)",
        (room_id, user_id, display_name, joined_at),
    )
    await conn.commit()


async def get_players(conn, room_id: str) -> list[Player]:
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


async def mark_player_left(conn, room_id: str, user_id: int, now: int) -> None:
    await conn.execute(
        "UPDATE player SET left_at = ? WHERE room_id = ? AND user_id = ?",
        (now, room_id, user_id),
    )
    await conn.commit()


async def find_open_room_for_user(conn, user_id: int) -> Optional[str]:
    cur = await conn.execute(
        "SELECT p.room_id FROM player p JOIN room r ON p.room_id = r.id"
        " WHERE p.user_id = ? AND p.left_at IS NULL"
        " AND r.status IN ('open','playing') LIMIT 1",
        (user_id,),
    )
    row = await cur.fetchone()
    return row["room_id"] if row else None


# ---------- Game / slots / rounds / answers / votes / score ----------
# The remaining helpers are added in Tasks 8–12 as each module needs them.
# Keeping insert helpers colocated with their first caller makes the plan
# easier to review. All SQL for those tables still lives in this file.
```

- [ ] **Step 5: Run tests — expect PASS**

```bash
pytest tests/test_db.py -v
```

Expected: 3 passing.

- [ ] **Step 6: Commit**

```bash
git add imposter/db.py tests/test_db.py pyproject.toml requirements.txt
git commit -m "Add SQLite schema and room/player helpers"
```

---

## Task 3: Cultural name generator (`content/names.py`)

**Files:**
- Create: `imposter/content/__init__.py` (empty)
- Create: `imposter/content/names.py`
- Create: `tests/test_names.py`

- [ ] **Step 1: Write the failing test**

`tests/test_names.py`:

```python
"""Name generator: pool size, uniqueness, determinism under seed."""
import random

from imposter.content import names


def test_pool_has_enough_names():
    assert len(names.POOL) >= 40


def test_pick_returns_n_distinct_names():
    rng = random.Random(0)
    picked = names.pick(5, rng=rng)
    assert len(picked) == 5
    assert len(set(picked)) == 5
    assert all(n in names.POOL for n in picked)


def test_pick_more_than_pool_raises():
    rng = random.Random(0)
    try:
        names.pick(9999, rng=rng)
    except ValueError as e:
        assert "not enough" in str(e).lower()
    else:
        raise AssertionError("expected ValueError")
```

- [ ] **Step 2: Run test — expect FAIL**

```bash
pytest tests/test_names.py -v
```

- [ ] **Step 3: Create `imposter/content/__init__.py` (empty)**

```bash
touch imposter/content/__init__.py
```

- [ ] **Step 4: Implement `imposter/content/names.py`**

```python
"""Culturally-neutral-ish first-name pool for Imposter fake-name assignment.

Names lean Uzbek / Russian / common-international to blend in mixed lobbies.
Pool >= 40 so two consecutive 10-player games can't accidentally reuse names.
"""
from __future__ import annotations

import random
from typing import Optional

POOL: list[str] = [
    # Uzbek-common
    "Dilnoza", "Javohir", "Ozoda", "Ulug'bek", "Kamron", "Nigora",
    "Sardor", "Malika", "Jasur", "Zuhra", "Akmal", "Madina",
    "Otabek", "Laylo", "Ruslan", "Kamila",
    # Russian-common
    "Dmitry", "Anastasia", "Ivan", "Olga", "Nikita", "Ekaterina",
    "Pavel", "Yulia",
    # Pan-Turkic / neutral
    "Aziz", "Sevara", "Temur", "Muslima", "Rustam", "Feruza",
    # International
    "Leo", "Mia", "Noah", "Ava", "Ethan", "Sofia", "Omar", "Zara",
    "Hana", "Reza", "Aria", "Kai",
]


def pick(n: int, *, rng: Optional[random.Random] = None) -> list[str]:
    """Return n distinct names from the pool. Raises if n > pool size."""
    if n > len(POOL):
        raise ValueError(f"not enough names in pool ({len(POOL)}) for n={n}")
    rng = rng or random.Random()
    return rng.sample(POOL, n)
```

- [ ] **Step 5: Run tests — expect PASS**

```bash
pytest tests/test_names.py -v
```

Expected: 3 passing.

- [ ] **Step 6: Commit**

```bash
git add imposter/content/ tests/test_names.py
git commit -m "Add cultural fake-name pool and picker"
```

---

## Task 4: AI persona pool (`content/persona.py`)

**Files:**
- Create: `imposter/content/persona.py`
- Create: `tests/test_persona.py`

- [ ] **Step 1: Write the failing test**

`tests/test_persona.py`:

```python
import random

from imposter.content import persona


def test_pool_has_eight_plus_personas():
    assert len(persona.POOL) >= 8


def test_every_persona_is_nonempty_string():
    assert all(isinstance(p, str) and len(p) > 40 for p in persona.POOL)


def test_pick_returns_one_persona_from_pool():
    rng = random.Random(0)
    p = persona.pick(rng=rng)
    assert p in persona.POOL
```

- [ ] **Step 2: Run test — expect FAIL**

```bash
pytest tests/test_persona.py -v
```

- [ ] **Step 3: Implement `imposter/content/persona.py`**

```python
"""Hand-written persona archetype strings used to anchor the AI's voice.

One is picked uniformly at random per game, held stable across all 3 rounds.
The persona is tone-flavoring only; the style corpus (humans' in-game answers)
does the real register-matching work.
"""
from __future__ import annotations

import random
from typing import Optional

POOL: list[str] = [
    "You are a 17-year-old high-schooler chatting with classmates. You write "
    "quickly and casually, in short-to-medium lengths. You use minimal "
    "punctuation, rarely capitalize, and occasionally make small typos. You "
    "don't use emojis unless the others in the chat do.",

    "You are a 25-year-old with a dry, slightly sarcastic sense of humor. "
    "Your answers are concise and often end with a half-joke. You punctuate "
    "correctly but skip exclamation points. You never use emojis.",

    "You are a chatty, over-enthusiastic person in your early twenties. Your "
    "messages run on, use lots of commas, and contain casual interjections "
    "like 'honestly', 'literally', 'low-key'. You might use one emoji in a "
    "long message but not more.",

    "You are a terse person who writes two- or three-word answers whenever "
    "possible. No elaboration unless asked. Lowercase and minimal punctuation.",

    "You are thoughtful and slightly earnest. Your answers are a sentence or "
    "two, well-constructed, with occasional hedging like 'I think' or 'maybe'. "
    "Proper capitalization and punctuation. No emojis.",

    "You are slangy and internet-fluent. You use shorthand ('idk', 'tbh', "
    "'ngl'), lowercase everything, and keep answers short. No emojis unless "
    "the rest of the room uses them.",

    "You are blunt and direct. Your answers are short, declarative, and a "
    "little rude around the edges without being mean. Standard punctuation.",

    "You are a playful, associative thinker who answers questions with a "
    "tangent or a fun comparison before getting to the point. Medium-length "
    "answers, relaxed register.",

    "You are cautious and polite. Your answers are soft-edged, often starting "
    "with 'hmm', 'well', or 'I guess'. Medium length, proper punctuation.",

    "You are a foodie and your answers often slip into food comparisons even "
    "when the question isn't about food. Casual register, medium length.",
]


def pick(*, rng: Optional[random.Random] = None) -> str:
    rng = rng or random.Random()
    return rng.choice(POOL)
```

- [ ] **Step 4: Run tests — expect PASS**

```bash
pytest tests/test_persona.py -v
```

Expected: 3 passing.

- [ ] **Step 5: Commit**

```bash
git add imposter/content/persona.py tests/test_persona.py
git commit -m "Add AI persona pool"
```

---

## Task 5: Question bank loader + seed bank (`content/questions.py` + `data/questions.json`)

**Files:**
- Create: `data/questions.json`
- Create: `imposter/content/questions.py`
- Create: `tests/test_questions.py`

- [ ] **Step 1: Write the failing test**

`tests/test_questions.py`:

```python
import random

import pytest

from imposter.content import questions


def test_default_bank_loads_and_has_seed_questions():
    bank = questions.load_default()
    assert len(bank) >= 40, "seed bank should have >= 40 questions"
    assert all(isinstance(q, str) for q in bank)
    assert all(10 <= len(q) <= 140 for q in bank)


def test_pick_returns_n_distinct_questions():
    bank = questions.load_default()
    rng = random.Random(0)
    picked = questions.pick(bank, 3, exclude=[], rng=rng)
    assert len(picked) == 3
    assert len(set(picked)) == 3


def test_pick_honours_exclude():
    bank = ["a", "b", "c", "d"]
    rng = random.Random(0)
    picked = questions.pick(bank, 2, exclude=["a", "b"], rng=rng)
    assert set(picked) <= {"c", "d"}


def test_pick_raises_when_not_enough_after_exclude():
    bank = ["a", "b"]
    rng = random.Random(0)
    with pytest.raises(ValueError):
        questions.pick(bank, 3, exclude=["a"], rng=rng)
```

- [ ] **Step 2: Run test — expect FAIL**

```bash
pytest tests/test_questions.py -v
```

- [ ] **Step 3: Create the seed bank**

`data/questions.json`:

```json
{
  "questions": [
    "If you were a vegetable, which one and why?",
    "What is the most overrated movie of all time?",
    "If you could instantly master any skill, what would you pick?",
    "What's a small thing that makes you unreasonably happy?",
    "Would you rather always be slightly cold or slightly too warm?",
    "If your week had an eighth day, what would you use it for?",
    "What's a food combination that sounds gross but you secretly love?",
    "If animals could talk, which species would be the most annoying?",
    "What's the worst superpower you can think of?",
    "If you could rename any common object, which and to what?",
    "Would you rather be famous for something embarrassing or unknown forever?",
    "What's a trend you never understood?",
    "If your life had a soundtrack, what's the first song?",
    "What's a fictional place you'd want to live in for a month?",
    "If you could make one rule everyone had to follow, what's the rule?",
    "What's the most useless talent you have?",
    "What's an opinion you'd never say out loud?",
    "If you had to eat one color of food for the rest of your life, which color?",
    "What is the weirdest thing you find relaxing?",
    "Would you rather lose all your saved photos or all your chat history?",
    "What's a small habit you'd recommend to anyone?",
    "What is the most overhyped drink?",
    "If you could erase one piece of slang from existence, which one?",
    "What animal do you think secretly hates humans the most?",
    "If you had to give up one sense for a week, which and why?",
    "What's a reasonable-sounding lie you've told?",
    "What's the most pointless argument you've ever had?",
    "Would you rather have a rewind button or a fast-forward button for your life?",
    "What movie do you judge people for liking?",
    "If your autobiography had to be one sentence, what's the sentence?",
    "What's a skill that sounds boring but is actually cool?",
    "What smell is oddly comforting to you?",
    "If emotions had colors, what color is envy?",
    "What's the worst-named product you can think of?",
    "Would you rather be the funniest or the smartest person in the room?",
    "What's the strangest compliment you've ever received?",
    "If silence had a flavor, what would it taste like?",
    "What's the most unnecessary feature on a modern phone?",
    "Would you rather never get a new song stuck in your head, or never forget a lyric?",
    "What's the most boring sport to watch on TV?",
    "If you could swap ages with someone for a day, who and why?",
    "What's a weirdly specific pet peeve you have?",
    "If clouds were edible, what would they taste like?",
    "What's a word you love the sound of but rarely use?",
    "What's the worst piece of advice you've ever been given?"
  ],
  "generated_at": "2026-04-24",
  "notes": "Seed bank written by hand. Replace via scripts/generate_questions.py for a bigger bank."
}
```

- [ ] **Step 4: Implement `imposter/content/questions.py`**

```python
"""Question-bank loader and picker."""
from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Iterable, Optional

_DEFAULT_BANK_PATH = Path(__file__).resolve().parents[2] / "data" / "questions.json"


def load_default() -> list[str]:
    return load(_DEFAULT_BANK_PATH)


def load(path: Path) -> list[str]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return list(raw["questions"])


def pick(
    bank: list[str],
    n: int,
    *,
    exclude: Iterable[str],
    rng: Optional[random.Random] = None,
) -> list[str]:
    rng = rng or random.Random()
    excluded = set(exclude)
    pool = [q for q in bank if q not in excluded]
    if len(pool) < n:
        raise ValueError(
            f"not enough questions: pool={len(pool)} after exclude, need {n}"
        )
    return rng.sample(pool, n)
```

- [ ] **Step 5: Run tests — expect PASS**

```bash
pytest tests/test_questions.py -v
```

Expected: 4 passing.

- [ ] **Step 6: Commit**

```bash
git add data/questions.json imposter/content/questions.py tests/test_questions.py
git commit -m "Add question bank loader and seed bank of ~45 questions"
```

---

## Task 6: AI adapter (`ai.py`)

**Files:**
- Create: `imposter/ai.py`
- Create: `tests/test_ai.py`

Design: `LLMAdapter` is a Protocol. `ClaudeHaikuAdapter` implements it. `generate_answer` takes `persona`, `question`, `style_corpus` (list of prior human-answer strings across rounds), and returns a string. Retry with backoff is handled by a wrapper helper `with_retries`. Tests stub the Anthropic client.

- [ ] **Step 1: Write the failing tests**

`tests/test_ai.py`:

```python
import asyncio
from unittest.mock import AsyncMock

import pytest

from imposter import ai


class _StubAdapter:
    """Minimal stub to test prompt-shape + corpus-handling helpers."""

    def __init__(self, reply: str = "idk, pineapple probably"):
        self.reply = reply
        self.calls: list[ai.Prompt] = []

    async def generate_answer(self, prompt: ai.Prompt) -> str:
        self.calls.append(prompt)
        return self.reply


async def test_build_prompt_includes_persona_and_question():
    prompt = ai.build_prompt(
        persona="You are a terse person.",
        question="What is the worst food?",
        style_corpus={1: ["ew celery", "lima beans obviously"]},
    )
    assert "terse person" in prompt.system
    assert "worst food" in prompt.user
    assert "ew celery" in prompt.user


async def test_stub_adapter_captures_prompt_and_returns_reply():
    stub = _StubAdapter(reply="celery ew")
    result = await stub.generate_answer(
        ai.build_prompt(persona="x", question="q", style_corpus={})
    )
    assert result == "celery ew"
    assert len(stub.calls) == 1


async def test_with_retries_retries_on_failure_then_succeeds():
    attempts = {"n": 0}

    async def flaky():
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise RuntimeError("boom")
        return "ok"

    result = await ai.with_retries(flaky, max_attempts=3, base_delay=0.0)
    assert result == "ok"
    assert attempts["n"] == 3


async def test_with_retries_gives_up_after_max_attempts():
    async def always_fails():
        raise RuntimeError("nope")

    with pytest.raises(RuntimeError):
        await ai.with_retries(always_fails, max_attempts=2, base_delay=0.0)
```

- [ ] **Step 2: Run test — expect FAIL**

```bash
pytest tests/test_ai.py -v
```

- [ ] **Step 3: Implement `imposter/ai.py`**

```python
"""LLM adapter. The only file that knows Anthropic exists.

Everything outside this module calls the LLMAdapter Protocol. Swap the
implementation (e.g. to Gemini) by writing a new class that satisfies the
Protocol and constructing that class in bot.py instead of ClaudeHaikuAdapter.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Awaitable, Callable, Optional, Protocol, TypeVar

log = logging.getLogger(__name__)

ANTHROPIC_MODEL = "claude-haiku-4-5-20251001"

_ANTI_PATTERNS = (
    "Rules:\n"
    "- Do NOT be the funniest, cleverest, or most polished answer. Blend to the middle.\n"
    "- Do NOT over-explain. No bullet points, numbered lists, or structured formatting.\n"
    "- Do NOT start with 'Well,', 'Honestly,', or any formal hedge unless others do.\n"
    "- Do NOT finish with a neat summary sentence.\n"
    "- If the humans' answers are short, yours must be short.\n"
    "- If they use slang, typos, lowercase, mirror some of that. Don't overdo it.\n"
    "- Respond in whatever language the humans' answers are in.\n"
    "- Output ONLY your answer text. No preamble, no quotation marks.\n"
)


@dataclass(frozen=True)
class Prompt:
    system: str
    user: str
    max_tokens: int = 120
    temperature: float = 0.9


class LLMAdapter(Protocol):
    async def generate_answer(self, prompt: Prompt) -> str: ...


def build_prompt(
    *,
    persona: str,
    question: str,
    style_corpus: dict[int, list[str]],
) -> Prompt:
    """Assemble the AI's answer-generation prompt.

    style_corpus: maps round_number -> list of human answers revealed so far
    in THIS game. Current-round humans' answers are expected to be included
    under the current round_number key.
    """
    if style_corpus:
        corpus_lines: list[str] = ["HUMAN ANSWERS TO STUDY (match this register):"]
        for rnd in sorted(style_corpus):
            corpus_lines.append(f"[round {rnd}]")
            for ans in style_corpus[rnd]:
                corpus_lines.append(f'- "{ans}"')
        corpus_block = "\n".join(corpus_lines)
    else:
        corpus_block = (
            "HUMAN ANSWERS TO STUDY: (none yet — answer in the persona's default"
            " register, short and casual)"
        )

    # Calibrate output length to the corpus: not longer than ~1.2× the longest
    # human answer in the corpus, floor of 30 tokens, ceiling of 120.
    all_answers = [a for answers in style_corpus.values() for a in answers]
    if all_answers:
        longest = max(len(a) for a in all_answers)
        # rough 4 chars / token
        max_tokens = max(30, min(120, int((longest / 4) * 1.2) + 10))
    else:
        max_tokens = 60

    system = (
        f"{persona}\n\n"
        "You are playing a game where you secretly are an AI among humans. "
        "Your goal: sound indistinguishable from the other humans in this "
        "specific game. You MUST match their tone, length, and style.\n\n"
        f"{_ANTI_PATTERNS}"
    )
    user = f"{corpus_block}\n\nQUESTION: {question}\n\nYour answer:"

    return Prompt(system=system, user=user, max_tokens=max_tokens, temperature=0.9)


class ClaudeHaikuAdapter:
    """Concrete LLMAdapter backed by Anthropic's Claude Haiku 4.5."""

    def __init__(self, api_key: str, model: str = ANTHROPIC_MODEL):
        import anthropic

        self._client = anthropic.AsyncAnthropic(api_key=api_key)
        self._model = model

    async def generate_answer(self, prompt: Prompt) -> str:
        msg = await self._client.messages.create(
            model=self._model,
            max_tokens=prompt.max_tokens,
            temperature=prompt.temperature,
            system=prompt.system,
            messages=[{"role": "user", "content": prompt.user}],
        )
        # Anthropic returns blocks; concatenate text blocks.
        parts: list[str] = []
        for block in msg.content:
            text = getattr(block, "text", None)
            if text:
                parts.append(text)
        return "".join(parts).strip()


T = TypeVar("T")


async def with_retries(
    op: Callable[[], Awaitable[T]],
    *,
    max_attempts: int = 3,
    base_delay: float = 2.0,
    max_delay: float = 10.0,
) -> T:
    """Run op() up to max_attempts with exponential backoff 2s → 5s → 10s."""
    delays = [0.0, base_delay, min(max_delay, base_delay * 2.5), max_delay]
    last_exc: Optional[BaseException] = None
    for attempt in range(max_attempts):
        if attempt > 0:
            await asyncio.sleep(delays[min(attempt, len(delays) - 1)])
        try:
            return await op()
        except Exception as exc:  # noqa: BLE001 — we intentionally retry anything
            last_exc = exc
            log.warning("LLM call failed attempt %d/%d: %r", attempt + 1, max_attempts, exc)
    assert last_exc is not None
    raise last_exc
```

- [ ] **Step 4: Run tests — expect PASS**

```bash
pytest tests/test_ai.py -v
```

Expected: 4 passing.

- [ ] **Step 5: Commit**

```bash
git add imposter/ai.py tests/test_ai.py
git commit -m "Add LLM adapter protocol, Claude Haiku impl, retry helper"
```

---

## Task 7: Game types and events (`game.py` — types only)

**Files:**
- Create: `imposter/game.py`
- Create: `tests/test_game_types.py`

This task only lays out enums, dataclasses, the event union, and the empty `Game` class skeleton. No behavior yet. Later tasks fill in methods.

- [ ] **Step 1: Write the failing test**

`tests/test_game_types.py`:

```python
from imposter import game


def test_phase_enum_values():
    assert game.Phase.LOBBY.value == "lobby"
    assert game.Phase.ANSWERING.value == "answering"
    assert game.Phase.REVEAL.value == "reveal"
    assert game.Phase.DISCUSSING.value == "discussing"
    assert game.Phase.VOTING.value == "voting"
    assert game.Phase.FINAL_REVEAL.value == "final_reveal"
    assert game.Phase.GAME_OVER.value == "game_over"


def test_events_are_dataclasses():
    from dataclasses import is_dataclass

    assert is_dataclass(game.AskPlayer)
    assert is_dataclass(game.BroadcastReveal)
    assert is_dataclass(game.BroadcastFinal)


def test_ask_player_event_construction():
    ev = game.AskPlayer(room_id="r1", user_id=42, text="Round 1: ...")
    assert ev.room_id == "r1"
    assert ev.user_id == 42
```

- [ ] **Step 2: Run test — expect FAIL**

```bash
pytest tests/test_game_types.py -v
```

- [ ] **Step 3: Implement `imposter/game.py` (types + skeleton only)**

```python
"""Game state machine. The only module that owns game rules.

This module is *Telegram-unaware*. It emits Event objects; a caller
(handlers.py in production, a test sink in tests) translates those into
actual Telegram API calls or records them for assertion.

Behavior methods (create_room, join_room, begin_game, submit_answer,
submit_vote, advance_phase, etc.) are added in Tasks 8–12. This task
only lays down types.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from enum import Enum
from typing import Awaitable, Callable, Optional, Union


class Phase(str, Enum):
    LOBBY = "lobby"
    ANSWERING = "answering"
    REVEAL = "reveal"
    DISCUSSING = "discussing"
    VOTING = "voting"
    FINAL_REVEAL = "final_reveal"
    GAME_OVER = "game_over"


# ---------- Events ----------
# These are the only things game.py emits outward. handlers.py translates
# each into a Telegram action. Tests collect them for assertions.

@dataclass(frozen=True)
class AskPlayer:
    """DM a specific player a prompt (question or vote)."""
    room_id: str
    user_id: int
    text: str
    # Optional inline-keyboard spec: list of (button_label, callback_data).
    buttons: Optional[list[tuple[str, str]]] = None


@dataclass(frozen=True)
class BroadcastLobby:
    """Announce lobby state (join/leave/start) to every participant."""
    room_id: str
    text: str


@dataclass(frozen=True)
class BroadcastReveal:
    """Post a round's revealed answers."""
    room_id: str
    round_number: int
    # [(fake_name, answer_text)] in shuffle order.
    answers: list[tuple[str, str]]


@dataclass(frozen=True)
class BroadcastDiscussionOpen:
    room_id: str
    round_number: int
    duration_s: int


@dataclass(frozen=True)
class BroadcastDiscussionMessage:
    """Solo-mode anonymous relay: rebroadcast a player message to all."""
    room_id: str
    text: str  # already prefixed "Anonymous: ..."


@dataclass(frozen=True)
class BroadcastFinal:
    """End-of-game reveal + leaderboard."""
    room_id: str
    ai_fake_name: str
    correct_voter_names: list[str]
    wrong_voter_names: list[str]
    leaderboard_lines: list[str]  # pre-rendered


@dataclass(frozen=True)
class BroadcastRoomClosed:
    room_id: str
    text: str


@dataclass(frozen=True)
class AbortGame:
    """Tell participants the game is abandoned (AI failure, crash recovery)."""
    room_id: str
    reason: str


Event = Union[
    AskPlayer,
    BroadcastLobby,
    BroadcastReveal,
    BroadcastDiscussionOpen,
    BroadcastDiscussionMessage,
    BroadcastFinal,
    BroadcastRoomClosed,
    AbortGame,
]


EventSink = Callable[[Event], Awaitable[None]]
"""Async callable that handles one emitted event. In production, handlers.py
provides this; in tests, a list-collector does."""


@dataclass
class GameConfig:
    """Tunable constants. Overridable in tests for fast timers."""
    answer_window_s: int = 45
    reveal_pause_s: int = 5
    discussion_s: int = 45
    vote_window_s: int = 60
    drama_pause_s: int = 10
    room_idle_timeout_s: int = 30 * 60
    min_players: int = 4
    max_players: int = 10
    char_cap: int = 200
    rounds_per_game: int = 3


DEFAULT_CONFIG = GameConfig()


# Behavior class — methods added in later tasks.
class GameEngine:
    """Holds the DB connection, LLM adapter, config, and event sink.

    Methods added in Tasks 8–12.
    """

    def __init__(
        self,
        conn,
        llm,
        emit: EventSink,
        config: GameConfig = DEFAULT_CONFIG,
        rng=None,
        now=None,
    ):
        import random
        import time as _time

        self.conn = conn
        self.llm = llm
        self.emit = emit
        self.config = config
        self.rng = rng or random.Random()
        self._now = now or (lambda: int(_time.time()))
        # room_id -> asyncio.Task running the phase timer
        self._timers: dict[str, asyncio.Task] = {}
```

- [ ] **Step 4: Run tests — expect PASS**

```bash
pytest tests/test_game_types.py -v
```

Expected: 3 passing.

- [ ] **Step 5: Commit**

```bash
git add imposter/game.py tests/test_game_types.py
git commit -m "Add Phase enum, Event union, GameEngine skeleton"
```

---

## Task 8: Room + player management (`game.py` — part 1)

**Files:**
- Modify: `imposter/game.py`
- Modify: `imposter/db.py` (add helper: `count_players_in_room`)
- Create: `tests/test_game_rooms.py`

- [ ] **Step 1: Write the failing tests**

`tests/test_game_rooms.py`:

```python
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
```

- [ ] **Step 2: Run test — expect FAIL**

```bash
pytest tests/test_game_rooms.py -v
```

- [ ] **Step 3: Extend `imposter/db.py` with one more helper**

Append to `imposter/db.py`:

```python
async def count_players_in_room(conn, room_id: str) -> int:
    cur = await conn.execute(
        "SELECT COUNT(*) AS c FROM player WHERE room_id = ? AND left_at IS NULL",
        (room_id,),
    )
    row = await cur.fetchone()
    return int(row["c"])
```

- [ ] **Step 4: Implement room/player methods + exceptions in `imposter/game.py`**

Add to `imposter/game.py`:

```python
# ---------- Exceptions ----------

class GameError(Exception):
    pass


class UnknownRoom(GameError):
    pass


class AlreadyInRoom(GameError):
    pass


class RoomFull(GameError):
    pass


class RoomNotOpen(GameError):
    pass


class NotHost(GameError):
    pass


class NotEnoughPlayers(GameError):
    pass


# ---------- ID generation ----------

_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # exclude confusing chars


def _gen_id(rng, length: int) -> str:
    return "".join(rng.choice(_ALPHABET) for _ in range(length))


# Extend GameEngine with room / player methods. Paste INSIDE class GameEngine:

    async def create_room(
        self,
        *,
        host_user_id: int,
        mode: str,
        host_display_name: str,
        group_chat_id: Optional[int] = None,
    ):
        from imposter import db as _db

        # Reject if host is already in an open room.
        existing = await _db.find_open_room_for_user(self.conn, host_user_id)
        if existing is not None:
            raise AlreadyInRoom(existing)

        assert mode in ("group", "solo")
        now = self._now()
        room_id = _gen_id(self.rng, 6)
        invite_token = _gen_id(self.rng, 8)
        await _db.insert_room(
            self.conn,
            room_id=room_id,
            host_user_id=host_user_id,
            mode=mode,
            group_chat_id=group_chat_id,
            invite_token=invite_token,
            created_at=now,
        )
        await _db.insert_player(
            self.conn,
            room_id=room_id,
            user_id=host_user_id,
            display_name=host_display_name,
            joined_at=now,
        )
        room = await _db.get_room(self.conn, room_id)
        await self.emit(BroadcastLobby(
            room_id=room_id,
            text=(
                f"Room created. Share this link to invite players:\n"
                f"t.me/YOUR_BOT?start={invite_token}\n\n"
                f"Minimum {self.config.min_players} players. /start_game when ready."
            ),
        ))
        return room

    async def join_room_by_token(
        self, *, invite_token: str, user_id: int, display_name: str
    ):
        from imposter import db as _db

        room = await _db.get_room_by_token(self.conn, invite_token)
        if room is None:
            raise UnknownRoom(invite_token)
        if room.status == "closed":
            raise RoomNotOpen(room.id)

        # Idempotency: already joined?
        players = await _db.get_players(self.conn, room.id)
        if any(p.user_id == user_id for p in players):
            return room

        # Already in a different open room?
        other = await _db.find_open_room_for_user(self.conn, user_id)
        if other is not None and other != room.id:
            raise AlreadyInRoom(other)

        # Room full?
        if len(players) >= self.config.max_players:
            raise RoomFull(room.id)

        now = self._now()
        await _db.insert_player(
            self.conn,
            room_id=room.id,
            user_id=user_id,
            display_name=display_name,
            joined_at=now,
        )
        await _db.touch_room(self.conn, room.id, now)
        count = await _db.count_players_in_room(self.conn, room.id)
        await self.emit(BroadcastLobby(
            room_id=room.id,
            text=f"{display_name} joined ({count}/{self.config.min_players}+).",
        ))
        return room

    async def close_room(self, *, room_id: str, reason: str) -> None:
        from imposter import db as _db

        await _db.set_room_status(self.conn, room_id, "closed")
        await self.emit(BroadcastRoomClosed(room_id=room_id, text=reason))
```

- [ ] **Step 5: Run tests — expect PASS**

```bash
pytest tests/test_game_rooms.py -v
```

Expected: 7 passing.

- [ ] **Step 6: Commit**

```bash
git add imposter/game.py imposter/db.py tests/test_game_rooms.py
git commit -m "Add room creation, join, and close to GameEngine"
```

---

## Task 9: Game start — slot assignment, question selection, first phase

**Files:**
- Modify: `imposter/game.py`
- Modify: `imposter/db.py` (add game/slot/round helpers)
- Create: `tests/test_game_begin.py`

- [ ] **Step 1: Write the failing tests**

`tests/test_game_begin.py`:

```python
import random

import pytest

from imposter import db, game


class _CollectingSink:
    def __init__(self):
        self.events = []

    async def __call__(self, ev):
        self.events.append(ev)


class _StubLLM:
    async def generate_answer(self, prompt):  # noqa: ARG002
        return "stub answer"


@pytest.fixture
async def eng_and_room():
    conn = await db.connect(":memory:")
    await db.init_schema(conn)
    sink = _CollectingSink()
    cfg = game.GameConfig(
        answer_window_s=0,  # disable real timers in this task's tests
        discussion_s=0,
        vote_window_s=0,
        drama_pause_s=0,
        reveal_pause_s=0,
    )
    eng = game.GameEngine(
        conn=conn, llm=_StubLLM(), emit=sink, config=cfg, rng=random.Random(0)
    )
    room = await eng.create_room(host_user_id=1, mode="solo", host_display_name="Host")
    for i in range(2, 5):
        await eng.join_room_by_token(
            invite_token=room.invite_token, user_id=i, display_name=f"P{i}"
        )
    sink.events.clear()
    yield eng, room, sink
    await conn.close()


async def test_begin_game_requires_host(eng_and_room):
    eng, room, _ = eng_and_room
    with pytest.raises(game.NotHost):
        await eng.begin_game(room_id=room.id, requester_user_id=99)


async def test_begin_game_requires_min_players(eng_and_room):
    eng, room, _ = eng_and_room
    # Mark all but the host as left.
    for uid in (2, 3, 4):
        await db.mark_player_left(eng.conn, room.id, uid, eng._now())
    with pytest.raises(game.NotEnoughPlayers):
        await eng.begin_game(room_id=room.id, requester_user_id=1)


async def test_begin_game_creates_game_and_slots(eng_and_room):
    eng, room, sink = eng_and_room
    g = await eng.begin_game(room_id=room.id, requester_user_id=1)
    assert g.status == "in_progress"
    assert g.current_phase == game.Phase.ANSWERING.value
    assert g.current_round == 1
    # Exactly N+1 slots: 4 humans + 1 AI.
    slots = await db.get_slots(eng.conn, g.id)
    assert len(slots) == 5
    ai_slots = [s for s in slots if s.user_id is None]
    assert len(ai_slots) == 1
    assert ai_slots[0].slot_index == g.ai_slot
    # 3 rounds with questions.
    rounds = await db.get_rounds(eng.conn, g.id)
    assert len(rounds) == 3
    assert all(r.question for r in rounds)


async def test_begin_game_asks_each_human_for_round1_answer(eng_and_room):
    eng, room, sink = eng_and_room
    await eng.begin_game(room_id=room.id, requester_user_id=1)
    asks = [e for e in sink.events if isinstance(e, game.AskPlayer)]
    # 4 humans asked.
    assert {a.user_id for a in asks} == {1, 2, 3, 4}
    assert all("Round 1" in a.text for a in asks)
```

- [ ] **Step 2: Run test — expect FAIL**

```bash
pytest tests/test_game_begin.py -v
```

- [ ] **Step 3: Extend `imposter/db.py` with game/slot/round helpers**

Append to `imposter/db.py`:

```python
# ---------- Game ----------

async def insert_game(
    conn,
    *,
    room_id: str,
    ai_slot: int,
    current_phase: str,
    now: int,
) -> int:
    cur = await conn.execute(
        "INSERT INTO game (room_id, status, ai_slot, current_phase, current_round,"
        " phase_started_at, started_at)"
        " VALUES (?, 'in_progress', ?, ?, 1, ?, ?)",
        (room_id, ai_slot, current_phase, now, now),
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
        phase_started_at=row["phase_started_at"],
        started_at=row["started_at"],
        completed_at=row["completed_at"],
    )


async def get_game(conn, game_id: int) -> Optional[Game]:
    cur = await conn.execute("SELECT * FROM game WHERE id = ?", (game_id,))
    return _row_to_game(await cur.fetchone())


async def get_active_game_for_room(conn, room_id: str) -> Optional[Game]:
    cur = await conn.execute(
        "SELECT * FROM game WHERE room_id = ? AND status = 'in_progress'"
        " ORDER BY id DESC LIMIT 1",
        (room_id,),
    )
    return _row_to_game(await cur.fetchone())


async def get_in_progress_games(conn) -> list[Game]:
    cur = await conn.execute(
        "SELECT * FROM game WHERE status = 'in_progress' ORDER BY id"
    )
    rows = await cur.fetchall()
    return [_row_to_game(r) for r in rows]


async def update_game_phase(
    conn,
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


async def set_game_status(conn, game_id: int, status: str, completed_at: Optional[int]) -> None:
    await conn.execute(
        "UPDATE game SET status=?, completed_at=? WHERE id=?",
        (status, completed_at, game_id),
    )
    await conn.commit()


# ---------- Slot ----------

async def insert_slots(conn, *, game_id: int, slots: list[tuple[int, Optional[int], str]]) -> None:
    # slots: [(slot_index, user_id_or_None, fake_name)]
    await conn.executemany(
        "INSERT INTO slot (game_id, slot_index, user_id, fake_name) VALUES (?, ?, ?, ?)",
        [(game_id, i, uid, name) for i, uid, name in slots],
    )
    await conn.commit()


async def get_slots(conn, game_id: int) -> list[Slot]:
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


async def mark_slot_kicked(conn, game_id: int, slot_index: int) -> None:
    await conn.execute(
        "UPDATE slot SET kicked = 1 WHERE game_id = ? AND slot_index = ?",
        (game_id, slot_index),
    )
    await conn.commit()


# ---------- Round ----------

async def insert_rounds(conn, *, game_id: int, questions: list[str], now: int) -> None:
    await conn.executemany(
        "INSERT INTO round (game_id, round_number, question, started_at) VALUES (?, ?, ?, ?)",
        [(game_id, i + 1, q, now) for i, q in enumerate(questions)],
    )
    await conn.commit()


async def get_rounds(conn, game_id: int) -> list[Round]:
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


async def mark_round_revealed(conn, game_id: int, round_number: int, now: int) -> None:
    await conn.execute(
        "UPDATE round SET revealed_at = ? WHERE game_id = ? AND round_number = ?",
        (now, game_id, round_number),
    )
    await conn.commit()
```

- [ ] **Step 4: Implement `begin_game` in `imposter/game.py`**

Add inside `GameEngine`:

```python
    async def begin_game(self, *, room_id: str, requester_user_id: int):
        from imposter import db as _db
        from imposter.content import names as _names
        from imposter.content import persona as _persona
        from imposter.content import questions as _questions

        room = await _db.get_room(self.conn, room_id)
        if room is None:
            raise UnknownRoom(room_id)
        if room.host_user_id != requester_user_id:
            raise NotHost(room_id)
        if room.status != "open":
            raise RoomNotOpen(room_id)

        players = await _db.get_players(self.conn, room_id)
        if len(players) < self.config.min_players:
            raise NotEnoughPlayers(len(players))

        now = self._now()
        n_slots = len(players) + 1  # + AI
        picked_names = _names.pick(n_slots, rng=self.rng)
        # Shuffle player ordering so humans can't infer each other's slot index.
        shuffled_players = list(players)
        self.rng.shuffle(shuffled_players)
        ai_slot = self.rng.randrange(n_slots)

        slot_rows: list[tuple[int, Optional[int], str]] = []
        human_cursor = 0
        for i in range(n_slots):
            if i == ai_slot:
                slot_rows.append((i, None, picked_names[i]))
            else:
                slot_rows.append((i, shuffled_players[human_cursor].user_id, picked_names[i]))
                human_cursor += 1

        qs = _questions.pick(
            _questions.load_default(),
            self.config.rounds_per_game,
            exclude=[],
            rng=self.rng,
        )

        await _db.set_room_status(self.conn, room_id, "playing")
        game_id = await _db.insert_game(
            self.conn,
            room_id=room_id,
            ai_slot=ai_slot,
            current_phase=Phase.ANSWERING.value,
            now=now,
        )
        await _db.insert_slots(self.conn, game_id=game_id, slots=slot_rows)
        await _db.insert_rounds(self.conn, game_id=game_id, questions=qs, now=now)

        # Store per-game persona in memory only (small state, fine to lose on restart).
        if not hasattr(self, "_persona_by_game"):
            self._persona_by_game: dict[int, str] = {}
        self._persona_by_game[game_id] = _persona.pick(rng=self.rng)

        # Emit BroadcastLobby + AskPlayer to each human.
        await self.emit(BroadcastLobby(
            room_id=room_id,
            text=f"Game started. {n_slots} players (including the AI). Round 1 coming up...",
        ))
        await self._ask_humans_for_answer(game_id=game_id, round_number=1)
        # Schedule answer-window timer.
        self._schedule_phase_timer(game_id=game_id, seconds=self.config.answer_window_s)
        return await _db.get_game(self.conn, game_id)

    async def _ask_humans_for_answer(self, *, game_id: int, round_number: int):
        from imposter import db as _db

        g = await _db.get_game(self.conn, game_id)
        rounds = await _db.get_rounds(self.conn, game_id)
        q = next(r.question for r in rounds if r.round_number == round_number)
        slots = await _db.get_slots(self.conn, game_id)
        for s in slots:
            if s.user_id is None or s.kicked:
                continue
            await self.emit(AskPlayer(
                room_id=g.room_id,
                user_id=s.user_id,
                text=(
                    f"Round {round_number} — Question:\n\n{q}\n\n"
                    f"Reply here with your answer. {self.config.answer_window_s}s."
                ),
            ))

    def _schedule_phase_timer(self, *, game_id: int, seconds: int):
        # Full timer logic lives in Task 11. Stub here returns immediately
        # when seconds == 0 (unit-test mode).
        if seconds <= 0:
            return
        # Real scheduling is added in Task 11.
```

- [ ] **Step 5: Run tests — expect PASS**

```bash
pytest tests/test_game_begin.py -v
```

Expected: 4 passing.

- [ ] **Step 6: Commit**

```bash
git add imposter/game.py imposter/db.py tests/test_game_begin.py
git commit -m "Add begin_game with slot assignment, question pick, and round-1 DMs"
```

---

## Task 10: Answer submission + AI generation trigger

**Files:**
- Modify: `imposter/game.py`
- Modify: `imposter/db.py` (add answer helpers)
- Create: `tests/test_game_answers.py`

- [ ] **Step 1: Write the failing tests**

`tests/test_game_answers.py`:

```python
import random

import pytest

from imposter import db, game


class _CollectingSink:
    def __init__(self):
        self.events = []

    async def __call__(self, ev):
        self.events.append(ev)


class _ScriptedLLM:
    def __init__(self, reply: str):
        self.reply = reply
        self.calls = 0

    async def generate_answer(self, prompt):  # noqa: ARG002
        self.calls += 1
        return self.reply


@pytest.fixture
async def four_player_game():
    conn = await db.connect(":memory:")
    await db.init_schema(conn)
    sink = _CollectingSink()
    cfg = game.GameConfig(answer_window_s=0, discussion_s=0, vote_window_s=0)
    llm = _ScriptedLLM(reply="idk, pineapple maybe")
    eng = game.GameEngine(conn=conn, llm=llm, emit=sink, config=cfg, rng=random.Random(0))
    room = await eng.create_room(host_user_id=1, mode="solo", host_display_name="H")
    for i in (2, 3, 4):
        await eng.join_room_by_token(
            invite_token=room.invite_token, user_id=i, display_name=f"P{i}"
        )
    g = await eng.begin_game(room_id=room.id, requester_user_id=1)
    sink.events.clear()
    yield eng, room, g, sink, llm
    await conn.close()


async def test_submit_answer_inserts_row(four_player_game):
    eng, _, g, _, _ = four_player_game
    await eng.submit_answer(game_id=g.id, user_id=1, text="celery")
    answers = await db.get_answers_for_round(eng.conn, g.id, 1)
    assert any(a.body == "celery" and a.is_ai is False for a in answers)


async def test_submit_answer_enforces_char_cap(four_player_game):
    eng, _, g, _, _ = four_player_game
    with pytest.raises(game.AnswerTooLong):
        await eng.submit_answer(game_id=g.id, user_id=1, text="x" * 201)


async def test_submit_answer_twice_rejected(four_player_game):
    eng, _, g, _, _ = four_player_game
    await eng.submit_answer(game_id=g.id, user_id=1, text="first")
    with pytest.raises(game.AlreadySubmitted):
        await eng.submit_answer(game_id=g.id, user_id=1, text="second")


async def test_submit_answer_from_non_slot_rejected(four_player_game):
    eng, _, g, _, _ = four_player_game
    with pytest.raises(game.NotInGame):
        await eng.submit_answer(game_id=g.id, user_id=99, text="ghost")


async def test_last_human_submission_triggers_ai_generation(four_player_game):
    eng, _, g, _, llm = four_player_game
    # Four humans submit.
    for uid, ans in ((1, "celery"), (2, "carrots"), (3, "cabbage"), (4, "onion")):
        await eng.submit_answer(game_id=g.id, user_id=uid, text=ans)
    # AI should have been called exactly once.
    assert llm.calls == 1
    # AI answer should be in the DB tagged is_ai=1.
    answers = await db.get_answers_for_round(eng.conn, g.id, 1)
    ai_answers = [a for a in answers if a.is_ai]
    assert len(ai_answers) == 1
    assert ai_answers[0].body == "idk, pineapple maybe"
```

- [ ] **Step 2: Run test — expect FAIL**

```bash
pytest tests/test_game_answers.py -v
```

- [ ] **Step 3: Extend `imposter/db.py` with answer helpers**

Append to `imposter/db.py`:

```python
# ---------- Answer ----------

async def insert_answer(
    conn,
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


async def get_answers_for_round(conn, game_id: int, round_number: int) -> list[Answer]:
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


async def get_all_answers_for_game(conn, game_id: int) -> list[Answer]:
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
```

- [ ] **Step 4: Add exceptions + `submit_answer` + AI-generation helper to `game.py`**

Add to `game.py`:

```python
# (top-level, alongside other exceptions)

class AnswerTooLong(GameError):
    pass


class AlreadySubmitted(GameError):
    pass


class NotInGame(GameError):
    pass


class WrongPhase(GameError):
    pass
```

Add inside `GameEngine`:

```python
    async def submit_answer(self, *, game_id: int, user_id: int, text: str) -> None:
        from imposter import db as _db

        if len(text) > self.config.char_cap:
            raise AnswerTooLong(len(text))
        g = await _db.get_game(self.conn, game_id)
        if g is None or g.status != "in_progress":
            raise WrongPhase("game not in progress")
        if g.current_phase != Phase.ANSWERING.value:
            raise WrongPhase(g.current_phase)
        slots = await _db.get_slots(self.conn, game_id)
        mine = next((s for s in slots if s.user_id == user_id), None)
        if mine is None:
            raise NotInGame(user_id)
        if mine.kicked:
            raise NotInGame("kicked")
        # Already submitted?
        existing = await _db.get_answers_for_round(self.conn, game_id, g.current_round)
        if any(a.slot_index == mine.slot_index for a in existing):
            raise AlreadySubmitted(mine.slot_index)

        await _db.insert_answer(
            self.conn,
            game_id=game_id,
            round_number=g.current_round,
            slot_index=mine.slot_index,
            body=text,
            is_ai=False,
            now=self._now(),
        )

        # Have all active humans submitted?
        active_human_slots = [s for s in slots if s.user_id is not None and not s.kicked]
        submitted_slots = {
            a.slot_index
            for a in await _db.get_answers_for_round(self.conn, game_id, g.current_round)
            if not a.is_ai
        }
        if submitted_slots >= {s.slot_index for s in active_human_slots}:
            await self._close_answer_window(game_id=game_id)

    async def _close_answer_window(self, *, game_id: int) -> None:
        """Called when all active humans submitted, or when the 45s timer expires.

        Generates the AI answer (if not already), then transitions to REVEAL.
        """
        from imposter import db as _db
        from imposter import ai as _ai

        g = await _db.get_game(self.conn, game_id)
        rnd = g.current_round
        # Cancel any pending timer for this game.
        self._cancel_timer(room_id=g.room_id)

        # If AI has not yet answered for this round, generate.
        existing = await _db.get_answers_for_round(self.conn, game_id, rnd)
        if not any(a.is_ai for a in existing):
            await self._generate_ai_answer(game_id=game_id, round_number=rnd)

        await self._reveal_round(game_id=game_id, round_number=rnd)

    async def _generate_ai_answer(self, *, game_id: int, round_number: int) -> None:
        from imposter import db as _db
        from imposter import ai as _ai

        rounds = await _db.get_rounds(self.conn, game_id)
        q = next(r.question for r in rounds if r.round_number == round_number)

        # Build style corpus across rounds 1..round_number (only human answers).
        all_ans = await _db.get_all_answers_for_game(self.conn, game_id)
        style_corpus: dict[int, list[str]] = {}
        for a in all_ans:
            if a.is_ai:
                continue
            if a.round_number > round_number:
                continue
            style_corpus.setdefault(a.round_number, []).append(a.body)

        persona = self._persona_by_game.get(game_id, "You are a casual chatter.")
        prompt = _ai.build_prompt(persona=persona, question=q, style_corpus=style_corpus)

        try:
            body = await _ai.with_retries(
                lambda: self.llm.generate_answer(prompt),
                max_attempts=3,
                base_delay=2.0,
            )
        except Exception as exc:
            await self._abort_game(game_id=game_id, reason=f"AI unavailable: {exc!r}")
            return

        body = (body or "").strip()
        if len(body) > self.config.char_cap:
            body = body[: self.config.char_cap]

        g = await _db.get_game(self.conn, game_id)
        await _db.insert_answer(
            self.conn,
            game_id=game_id,
            round_number=round_number,
            slot_index=g.ai_slot,
            body=body,
            is_ai=True,
            now=self._now(),
        )

    async def _abort_game(self, *, game_id: int, reason: str) -> None:
        from imposter import db as _db

        g = await _db.get_game(self.conn, game_id)
        now = self._now()
        await _db.set_game_status(self.conn, game_id, "abandoned", now)
        await _db.set_room_status(self.conn, g.room_id, "open")
        await self.emit(AbortGame(room_id=g.room_id, reason=reason))

    async def _reveal_round(self, *, game_id: int, round_number: int) -> None:
        """Stub. Full implementation in Task 11 (phase transitions)."""
        # Intentionally minimal here so Task 10's tests can pass. Task 11
        # replaces this body with the real REVEAL → DISCUSSING transition.
        pass

    def _cancel_timer(self, *, room_id: str) -> None:
        t = self._timers.pop(room_id, None)
        if t is not None and not t.done():
            t.cancel()
```

- [ ] **Step 5: Run tests — expect PASS**

```bash
pytest tests/test_game_answers.py -v
```

Expected: 5 passing.

- [ ] **Step 6: Commit**

```bash
git add imposter/game.py imposter/db.py tests/test_game_answers.py
git commit -m "Add answer submission, char cap, and AI-generation trigger"
```

---

## Task 11: Phase state machine + timers + drop handling

**Files:**
- Modify: `imposter/game.py`
- Create: `tests/test_game_phases.py`

Real timer scheduling, real phase transitions, real REVEAL/DISCUSSING/VOTING flow, drop handling on timeout.

- [ ] **Step 1: Write the failing tests**

`tests/test_game_phases.py`:

```python
import asyncio
import random

import pytest

from imposter import db, game


class _CollectingSink:
    def __init__(self):
        self.events = []

    async def __call__(self, ev):
        self.events.append(ev)


class _ScriptedLLM:
    def __init__(self, reply: str = "blend answer"):
        self.reply = reply
        self.calls = 0

    async def generate_answer(self, prompt):  # noqa: ARG002
        self.calls += 1
        return self.reply


def _fast_config():
    # Durations small enough that tests are fast but not zero (so the asyncio
    # timer task actually runs).
    return game.GameConfig(
        answer_window_s=1,  # real timer, 1s
        reveal_pause_s=0,
        discussion_s=1,
        vote_window_s=1,
        drama_pause_s=0,
        min_players=4,
    )


@pytest.fixture
async def in_round_1():
    conn = await db.connect(":memory:")
    await db.init_schema(conn)
    sink = _CollectingSink()
    llm = _ScriptedLLM()
    eng = game.GameEngine(
        conn=conn,
        llm=llm,
        emit=sink,
        config=_fast_config(),
        rng=random.Random(0),
    )
    room = await eng.create_room(host_user_id=1, mode="solo", host_display_name="H")
    for i in (2, 3, 4):
        await eng.join_room_by_token(
            invite_token=room.invite_token, user_id=i, display_name=f"P{i}"
        )
    g = await eng.begin_game(room_id=room.id, requester_user_id=1)
    sink.events.clear()
    yield eng, room, g, sink, llm
    # Cancel any remaining tasks.
    for t in list(eng._timers.values()):
        t.cancel()
    await asyncio.sleep(0)
    await conn.close()


async def test_answer_window_timer_closes_round_even_if_nobody_submits(in_round_1):
    eng, _, g, sink, llm = in_round_1
    # Wait for the 1-second answer window to expire.
    await asyncio.sleep(1.3)
    # AI should have been generated (once).
    assert llm.calls == 1
    # Reveal broadcast should have been emitted for round 1.
    reveals = [e for e in sink.events if isinstance(e, game.BroadcastReveal)]
    assert any(r.round_number == 1 for r in reveals)


async def test_non_submitter_is_kicked_for_subsequent_rounds(in_round_1):
    eng, _, g, sink, _ = in_round_1
    # P3 and P4 submit; P2 does NOT.
    await eng.submit_answer(game_id=g.id, user_id=1, text="a")
    await eng.submit_answer(game_id=g.id, user_id=3, text="b")
    await eng.submit_answer(game_id=g.id, user_id=4, text="c")
    # Let the 1s timer fire for the ANSWERING phase (p2 never submits).
    await asyncio.sleep(1.3)
    slots = await db.get_slots(eng.conn, g.id)
    p2_slot = next(s for s in slots if s.user_id == 2)
    assert p2_slot.kicked is True


async def test_reveal_transitions_to_discussing_and_then_to_round2(in_round_1):
    eng, _, g, sink, _ = in_round_1
    # All four humans submit → AI answers → reveal → discussing → next round.
    for uid in (1, 2, 3, 4):
        await eng.submit_answer(game_id=g.id, user_id=uid, text=f"ans{uid}")
    # After all humans submit, AI runs + reveal + discussion-start are immediate.
    await asyncio.sleep(0.05)
    # We should see a BroadcastDiscussionOpen.
    assert any(
        isinstance(e, game.BroadcastDiscussionOpen) and e.round_number == 1
        for e in sink.events
    )
    # Wait out the 1s discussion window.
    await asyncio.sleep(1.2)
    # Round 2 should have begun: AskPlayer events for round 2.
    round2_asks = [
        e for e in sink.events if isinstance(e, game.AskPlayer) and "Round 2" in e.text
    ]
    assert len(round2_asks) == 4


async def test_after_round_3_transitions_to_voting(in_round_1):
    eng, _, g, sink, _ = in_round_1
    # Play through 3 rounds quickly.
    for rnd in (1, 2, 3):
        reloaded = await db.get_game(eng.conn, g.id)
        assert reloaded.current_round == rnd
        for uid in (1, 2, 3, 4):
            await eng.submit_answer(game_id=g.id, user_id=uid, text=f"r{rnd}-u{uid}")
        # Let discussion window elapse.
        if rnd < 3:
            await asyncio.sleep(1.2)
    # After round 3 discussion, should transition to VOTING.
    await asyncio.sleep(1.2)
    g_after = await db.get_game(eng.conn, g.id)
    assert g_after.current_phase == game.Phase.VOTING.value
    # Each human should have received an AskPlayer with vote buttons.
    vote_asks = [
        e for e in sink.events
        if isinstance(e, game.AskPlayer) and e.buttons is not None
    ]
    assert len(vote_asks) >= 4
```

- [ ] **Step 2: Run test — expect FAIL**

```bash
pytest tests/test_game_phases.py -v
```

- [ ] **Step 3: Replace timer + phase methods in `game.py`**

Replace `_schedule_phase_timer` and `_reveal_round` with the full implementations below, and add the new methods:

```python
    def _schedule_phase_timer(self, *, game_id: int, seconds: int) -> None:
        """Schedule the next phase-boundary transition for this game.

        Caller must have ALREADY updated game.current_phase and
        phase_started_at to reflect the phase we're entering.
        """
        if seconds <= 0:
            # Tests frequently use 0 to disable automatic phase advance.
            return

        async def _fire():
            try:
                await asyncio.sleep(seconds)
            except asyncio.CancelledError:
                return
            try:
                await self._on_phase_timeout(game_id=game_id)
            except Exception as exc:  # pragma: no cover — log and move on
                import logging
                logging.getLogger(__name__).exception(
                    "phase timeout for game %d failed: %r", game_id, exc
                )

        from imposter import db as _db

        room_id = None

        async def _setup_and_fire():
            nonlocal room_id
            g = await _db.get_game(self.conn, game_id)
            if g is None:
                return
            room_id = g.room_id
            await _fire()

        task = asyncio.create_task(_setup_and_fire())
        # We don't know room_id yet; register after setup. For cancellation we
        # key on game.room_id captured from DB at schedule time instead.
        asyncio.create_task(self._register_timer(game_id=game_id, task=task))

    async def _register_timer(self, *, game_id: int, task: asyncio.Task) -> None:
        from imposter import db as _db

        g = await _db.get_game(self.conn, game_id)
        if g is not None:
            self._timers[g.room_id] = task

    async def _on_phase_timeout(self, *, game_id: int) -> None:
        """The timer for game's current phase expired — advance."""
        from imposter import db as _db

        g = await _db.get_game(self.conn, game_id)
        if g is None or g.status != "in_progress":
            return
        phase = Phase(g.current_phase)
        if phase is Phase.ANSWERING:
            # Kick anyone who didn't submit.
            await self._kick_nonresponders(game_id=game_id, round_number=g.current_round)
            await self._close_answer_window(game_id=game_id)
        elif phase is Phase.DISCUSSING:
            await self._end_discussion(game_id=game_id)
        elif phase is Phase.VOTING:
            await self._close_voting(game_id=game_id)
        else:
            pass  # Other phases don't use this timer.

    async def _kick_nonresponders(self, *, game_id: int, round_number: int) -> None:
        from imposter import db as _db

        slots = await _db.get_slots(self.conn, game_id)
        answered = {
            a.slot_index
            for a in await _db.get_answers_for_round(self.conn, game_id, round_number)
        }
        for s in slots:
            if s.user_id is None or s.kicked:
                continue
            if s.slot_index not in answered:
                await _db.mark_slot_kicked(self.conn, game_id, s.slot_index)

    async def _reveal_round(self, *, game_id: int, round_number: int) -> None:
        """Transition ANSWERING → REVEAL → DISCUSSING for round_number."""
        from imposter import db as _db

        now = self._now()
        await _db.mark_round_revealed(self.conn, game_id, round_number, now)
        # Move to REVEAL.
        await _db.update_game_phase(
            self.conn, game_id=game_id, phase=Phase.REVEAL.value,
            round_number=round_number, phase_started_at=now,
        )
        g = await _db.get_game(self.conn, game_id)
        slots = await _db.get_slots(self.conn, game_id)
        answers = await _db.get_answers_for_round(self.conn, game_id, round_number)

        # Build the (fake_name, body) list, excluding kicked slots UNLESS they
        # have an answer from this round (we don't retroactively erase).
        slot_by_index = {s.slot_index: s for s in slots}
        shown: list[tuple[int, str, str]] = []
        for a in answers:
            s = slot_by_index[a.slot_index]
            if s.kicked and round_number > 1 and not any(
                x.slot_index == s.slot_index and x.round_number == round_number
                for x in answers
            ):
                continue
            shown.append((a.slot_index, s.fake_name, a.body))

        self.rng.shuffle(shown)
        await self.emit(BroadcastReveal(
            room_id=g.room_id,
            round_number=round_number,
            answers=[(name, body) for _i, name, body in shown],
        ))

        # Move to DISCUSSING immediately.
        now2 = self._now()
        await _db.update_game_phase(
            self.conn, game_id=game_id, phase=Phase.DISCUSSING.value,
            round_number=round_number, phase_started_at=now2,
        )
        await self.emit(BroadcastDiscussionOpen(
            room_id=g.room_id,
            round_number=round_number,
            duration_s=self.config.discussion_s,
        ))
        self._schedule_phase_timer(game_id=game_id, seconds=self.config.discussion_s)

    async def _end_discussion(self, *, game_id: int) -> None:
        from imposter import db as _db

        g = await _db.get_game(self.conn, game_id)
        if g.current_round < self.config.rounds_per_game:
            # Next round.
            now = self._now()
            next_round = g.current_round + 1
            await _db.update_game_phase(
                self.conn, game_id=game_id, phase=Phase.ANSWERING.value,
                round_number=next_round, phase_started_at=now,
            )
            await self._ask_humans_for_answer(game_id=game_id, round_number=next_round)
            self._schedule_phase_timer(
                game_id=game_id, seconds=self.config.answer_window_s
            )
        else:
            await self._begin_voting(game_id=game_id)

    async def _begin_voting(self, *, game_id: int) -> None:
        from imposter import db as _db

        now = self._now()
        await _db.update_game_phase(
            self.conn, game_id=game_id, phase=Phase.VOTING.value,
            round_number=self.config.rounds_per_game, phase_started_at=now,
        )
        g = await _db.get_game(self.conn, game_id)
        slots = await _db.get_slots(self.conn, game_id)
        all_answers = await _db.get_all_answers_for_game(self.conn, game_id)

        # Build summary lines per slot: "Dilnoza:\n  R1: ...\n  R2: ...\n  R3: ..."
        by_slot: dict[int, list[str]] = {}
        slot_names = {s.slot_index: s.fake_name for s in slots}
        for a in all_answers:
            by_slot.setdefault(a.slot_index, []).append(
                f"  R{a.round_number}: {a.body}"
            )
        summary_blocks: list[str] = []
        # Stable display order = slot_index
        for idx in sorted(by_slot):
            summary_blocks.append(f"{slot_names[idx]}:\n" + "\n".join(by_slot[idx]))
        summary = "\n\n".join(summary_blocks)

        # Build inline keyboard: one button per non-kicked slot, excluding the
        # voter's own slot. Callback data = "vote:<game_id>:<slot_index>".
        buttons_base: list[tuple[str, str]] = [
            (s.fake_name, f"vote:{game_id}:{s.slot_index}")
            for s in slots
            if not s.kicked
        ]
        for s in slots:
            if s.user_id is None or s.kicked:
                continue
            my_buttons = [b for b in buttons_base if not b[1].endswith(f":{s.slot_index}")]
            await self.emit(AskPlayer(
                room_id=g.room_id,
                user_id=s.user_id,
                text=f"All 3 rounds done. Who's the AI?\n\n{summary}",
                buttons=my_buttons,
            ))
        self._schedule_phase_timer(game_id=game_id, seconds=self.config.vote_window_s)

    async def _close_voting(self, *, game_id: int) -> None:
        """Hand off to scoring + final reveal. Real body in Task 12."""
        # Task 12 fills this in.
        pass
```

- [ ] **Step 4: Run tests — expect PASS**

```bash
pytest tests/test_game_phases.py -v
```

Expected: 4 passing. (If `test_reveal_transitions_to_discussing_and_then_to_round2` fails because the discussion timer ran away, re-check that `_schedule_phase_timer` is being called inside `_reveal_round`.)

- [ ] **Step 5: Commit**

```bash
git add imposter/game.py tests/test_game_phases.py
git commit -m "Add phase state machine, timers, drop handling, voting intro"
```

---

## Task 12: Voting + scoring settlement (`game.py` part 5 + `scoring.py`)

**Files:**
- Create: `imposter/scoring.py`
- Modify: `imposter/game.py`
- Modify: `imposter/db.py` (vote + score helpers)
- Create: `tests/test_scoring.py`
- Create: `tests/test_game_voting.py`

- [ ] **Step 1: Write scoring tests**

`tests/test_scoring.py`:

```python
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
        conn, room_id="r1", ai_slot=2, current_phase="voting", now=now,
    )
    await db.insert_slots(conn, game_id=game_id, slots=[
        (0, 1, "A"), (1, 2, "B"), (2, None, "C_AI"), (3, 3, "D"), (4, 4, "E"),
    ])
    yield conn, game_id
    await conn.close()


async def test_settle_game_credits_correct_voters(conn_with_room_and_game):
    conn, game_id = conn_with_room_and_game
    # Users 1 and 3 vote for slot 2 (correct — that's the AI slot).
    # Users 2 and 4 vote for slot 0 (wrong).
    await db.insert_vote(conn, game_id=game_id, voter_user_id=1, target_slot=2, now=0, correct=True)
    await db.insert_vote(conn, game_id=game_id, voter_user_id=2, target_slot=0, now=0, correct=False)
    await db.insert_vote(conn, game_id=game_id, voter_user_id=3, target_slot=2, now=0, correct=True)
    await db.insert_vote(conn, game_id=game_id, voter_user_id=4, target_slot=0, now=0, correct=False)
    result = await scoring.settle_game(conn, game_id=game_id)
    assert result.ai_slot == 2
    assert {(v.user_id, v.correct) for v in result.votes} == {
        (1, True), (2, False), (3, True), (4, False),
    }
    # Score rows updated.
    lb = await scoring.get_leaderboard(conn, room_id="r1")
    points_by_user = {u: p for u, p, _g, _n in lb}
    assert points_by_user[1] == 1
    assert points_by_user[3] == 1
    assert points_by_user.get(2, 0) == 0
    assert points_by_user.get(4, 0) == 0
```

`tests/test_game_voting.py`:

```python
import asyncio
import random

import pytest

from imposter import db, game


class _Sink:
    def __init__(self):
        self.events = []

    async def __call__(self, ev):
        self.events.append(ev)


class _LLM:
    async def generate_answer(self, prompt):  # noqa: ARG002
        return "blend answer"


@pytest.fixture
async def at_voting_phase():
    conn = await db.connect(":memory:")
    await db.init_schema(conn)
    sink = _Sink()
    cfg = game.GameConfig(
        answer_window_s=0, discussion_s=0, vote_window_s=1, drama_pause_s=0,
        min_players=4,
    )
    eng = game.GameEngine(conn=conn, llm=_LLM(), emit=sink, config=cfg, rng=random.Random(0))
    room = await eng.create_room(host_user_id=1, mode="solo", host_display_name="H")
    for i in (2, 3, 4):
        await eng.join_room_by_token(
            invite_token=room.invite_token, user_id=i, display_name=f"P{i}"
        )
    g = await eng.begin_game(room_id=room.id, requester_user_id=1)
    # Play 3 rounds instantly (timers disabled via answer_window_s=0, discussion_s=0).
    for rnd in (1, 2, 3):
        for uid in (1, 2, 3, 4):
            await eng.submit_answer(game_id=g.id, user_id=uid, text=f"r{rnd}u{uid}")
    g = await db.get_game(conn, g.id)
    sink.events.clear()
    yield eng, g, sink
    await conn.close()


async def test_submit_vote_records_correctness(at_voting_phase):
    eng, g, _ = at_voting_phase
    await eng.submit_vote(game_id=g.id, voter_user_id=1, target_slot=g.ai_slot)
    votes = await db.get_votes_for_game(eng.conn, g.id)
    assert any(v.voter_user_id == 1 and v.correct for v in votes)


async def test_last_vote_triggers_final_reveal(at_voting_phase):
    eng, g, sink = at_voting_phase
    # All 4 humans vote.
    await eng.submit_vote(game_id=g.id, voter_user_id=1, target_slot=g.ai_slot)
    await eng.submit_vote(game_id=g.id, voter_user_id=2, target_slot=g.ai_slot)
    await eng.submit_vote(game_id=g.id, voter_user_id=3, target_slot=0)
    await eng.submit_vote(game_id=g.id, voter_user_id=4, target_slot=0)
    # Small yield so the transition tasks run.
    await asyncio.sleep(0.05)
    finals = [e for e in sink.events if isinstance(e, game.BroadcastFinal)]
    assert len(finals) == 1
    # Game marked completed.
    g_after = await db.get_game(eng.conn, g.id)
    assert g_after.status == "completed"
    # Room reopened (leaderboard continues).
    room = await db.get_room(eng.conn, g.room_id)
    assert room.status == "open"


async def test_voting_timer_forces_final_with_partial_votes(at_voting_phase):
    eng, g, sink = at_voting_phase
    await eng.submit_vote(game_id=g.id, voter_user_id=1, target_slot=g.ai_slot)
    # Three humans don't vote; 1s timer fires.
    await asyncio.sleep(1.3)
    finals = [e for e in sink.events if isinstance(e, game.BroadcastFinal)]
    assert len(finals) == 1
```

- [ ] **Step 2: Run tests — expect FAIL**

```bash
pytest tests/test_scoring.py tests/test_game_voting.py -v
```

- [ ] **Step 3: Extend `imposter/db.py` with vote + score helpers**

Append:

```python
# ---------- Vote ----------

async def insert_vote(
    conn,
    *,
    game_id: int,
    voter_user_id: int,
    target_slot: int,
    now: int,
    correct: bool,
) -> None:
    await conn.execute(
        "INSERT OR REPLACE INTO vote (game_id, voter_user_id, target_slot, cast_at, correct)"
        " VALUES (?, ?, ?, ?, ?)",
        (game_id, voter_user_id, target_slot, now, 1 if correct else 0),
    )
    await conn.commit()


async def get_votes_for_game(conn, game_id: int) -> list[Vote]:
    cur = await conn.execute("SELECT * FROM vote WHERE game_id = ?", (game_id,))
    rows = await cur.fetchall()
    return [
        Vote(
            game_id=r["game_id"],
            voter_user_id=r["voter_user_id"],
            target_slot=r["target_slot"],
            cast_at=r["cast_at"],
            correct=bool(r["correct"]),
        )
        for r in rows
    ]


# ---------- Score ----------

async def upsert_score(conn, *, room_id: str, user_id: int, add_points: int, add_games: int) -> None:
    await conn.execute(
        "INSERT INTO score (room_id, user_id, points, games) VALUES (?, ?, ?, ?)"
        " ON CONFLICT(room_id, user_id) DO UPDATE SET"
        "   points = points + excluded.points,"
        "   games = games + excluded.games",
        (room_id, user_id, add_points, add_games),
    )
    await conn.commit()


async def get_score_rows(conn, room_id: str) -> list[tuple[int, int, int, str]]:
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
```

- [ ] **Step 4: Implement `imposter/scoring.py`**

```python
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
```

- [ ] **Step 5: Implement `submit_vote` + `_close_voting` + `_finalize_game` in `game.py`**

Add to `game.py`:

```python
# New exceptions
class AlreadyVoted(GameError):
    pass


# Inside GameEngine:

    async def submit_vote(self, *, game_id: int, voter_user_id: int, target_slot: int) -> None:
        from imposter import db as _db

        g = await _db.get_game(self.conn, game_id)
        if g is None or g.status != "in_progress":
            raise WrongPhase("game not in progress")
        if g.current_phase != Phase.VOTING.value:
            raise WrongPhase(g.current_phase)
        slots = await _db.get_slots(self.conn, game_id)
        mine = next((s for s in slots if s.user_id == voter_user_id), None)
        if mine is None or mine.kicked:
            raise NotInGame(voter_user_id)

        # Prevent voting for your own slot or a kicked slot (UI already hides, belt&braces).
        target = next((s for s in slots if s.slot_index == target_slot), None)
        if target is None or target.kicked or target.slot_index == mine.slot_index:
            raise GameError("invalid target")

        # Already voted?
        existing = await _db.get_votes_for_game(self.conn, game_id)
        if any(v.voter_user_id == voter_user_id for v in existing):
            raise AlreadyVoted(voter_user_id)

        correct = target_slot == g.ai_slot
        await _db.insert_vote(
            self.conn,
            game_id=game_id,
            voter_user_id=voter_user_id,
            target_slot=target_slot,
            now=self._now(),
            correct=correct,
        )

        # All active humans voted?
        active_humans = [s.user_id for s in slots if s.user_id is not None and not s.kicked]
        voters = {v.voter_user_id for v in await _db.get_votes_for_game(self.conn, game_id)}
        if voters >= set(active_humans):
            await self._close_voting(game_id=game_id)

    async def _close_voting(self, *, game_id: int) -> None:
        from imposter import db as _db
        from imposter import scoring as _scoring

        self._cancel_timer(room_id=(await _db.get_game(self.conn, game_id)).room_id)
        settlement = await _scoring.settle_game(self.conn, game_id=game_id)

        g = await _db.get_game(self.conn, game_id)
        await self.emit(BroadcastFinal(
            room_id=g.room_id,
            ai_fake_name=settlement.ai_fake_name,
            correct_voter_names=settlement.correct_voter_names,
            wrong_voter_names=settlement.wrong_voter_names,
            leaderboard_lines=settlement.leaderboard_lines,
        ))

        # Transition to GAME_OVER; room reopens so host can start another game.
        now = self._now()
        await _db.update_game_phase(
            self.conn, game_id=game_id, phase=Phase.GAME_OVER.value,
            round_number=g.current_round, phase_started_at=now,
        )
        await _db.set_game_status(self.conn, game_id, "completed", now)
        await _db.set_room_status(self.conn, g.room_id, "open")
```

- [ ] **Step 6: Run tests — expect PASS**

```bash
pytest tests/test_scoring.py tests/test_game_voting.py -v
```

Expected: 1 + 3 passing.

- [ ] **Step 7: Commit**

```bash
git add imposter/scoring.py imposter/game.py imposter/db.py tests/test_scoring.py tests/test_game_voting.py
git commit -m "Add voting, scoring, leaderboard, and final-reveal broadcast"
```

---

## Task 13: Crash recovery on bot startup

**Files:**
- Modify: `imposter/game.py`
- Create: `tests/test_crash_recovery.py`

- [ ] **Step 1: Write the failing test**

`tests/test_crash_recovery.py`:

```python
import random
import time

import pytest

from imposter import db, game


class _Sink:
    def __init__(self):
        self.events = []

    async def __call__(self, ev):
        self.events.append(ev)


class _LLM:
    async def generate_answer(self, prompt):  # noqa: ARG002
        return "x"


async def test_resume_aborts_games_caught_in_stale_ai_generation():
    conn = await db.connect(":memory:")
    await db.init_schema(conn)
    # Seed a game that was in ANSWERING with phase_started_at FAR in the past.
    now_past = int(time.time()) - 3600
    await db.insert_room(
        conn, room_id="r", host_user_id=1, mode="solo", group_chat_id=None,
        invite_token="t", created_at=now_past,
    )
    for uid in (1, 2, 3, 4):
        await db.insert_player(conn, room_id="r", user_id=uid, display_name=f"U{uid}", joined_at=now_past)
    game_id = await db.insert_game(
        conn, room_id="r", ai_slot=0, current_phase="answering", now=now_past,
    )
    await db.insert_slots(conn, game_id=game_id, slots=[
        (0, None, "AI"), (1, 1, "A"), (2, 2, "B"), (3, 3, "C"), (4, 4, "D"),
    ])
    await db.insert_rounds(
        conn, game_id=game_id, questions=["q1", "q2", "q3"], now=now_past,
    )

    sink = _Sink()
    cfg = game.GameConfig(answer_window_s=45)
    eng = game.GameEngine(conn=conn, llm=_LLM(), emit=sink, config=cfg, rng=random.Random(0))
    await eng.resume_in_progress_games()

    # Game should be abandoned.
    g = await db.get_game(conn, game_id)
    assert g.status == "abandoned"
    # Abort broadcast emitted.
    assert any(isinstance(e, game.AbortGame) for e in sink.events)
    await conn.close()


async def test_resume_reschedules_live_phase():
    conn = await db.connect(":memory:")
    await db.init_schema(conn)
    now = int(time.time())
    await db.insert_room(
        conn, room_id="r2", host_user_id=1, mode="solo", group_chat_id=None,
        invite_token="t2", created_at=now,
    )
    for uid in (1, 2, 3, 4):
        await db.insert_player(conn, room_id="r2", user_id=uid, display_name=f"U{uid}", joined_at=now)
    # Game entered DISCUSSING 5 seconds ago; discussion is 45s, so 40s left.
    game_id = await db.insert_game(
        conn, room_id="r2", ai_slot=0, current_phase="discussing", now=now - 5,
    )
    await db.insert_slots(conn, game_id=game_id, slots=[
        (0, None, "AI"), (1, 1, "A"), (2, 2, "B"), (3, 3, "C"), (4, 4, "D"),
    ])
    await db.insert_rounds(conn, game_id=game_id, questions=["q1", "q2", "q3"], now=now - 10)

    sink = _Sink()
    eng = game.GameEngine(
        conn=conn, llm=_LLM(), emit=sink,
        config=game.GameConfig(discussion_s=45),
        rng=random.Random(0),
    )
    await eng.resume_in_progress_games()
    g = await db.get_game(conn, game_id)
    assert g.status == "in_progress"  # not aborted
    # A timer should be registered for this room.
    assert "r2" in eng._timers
    # Cancel so the test doesn't hang.
    eng._timers["r2"].cancel()
    await conn.close()
```

- [ ] **Step 2: Run test — expect FAIL**

```bash
pytest tests/test_crash_recovery.py -v
```

- [ ] **Step 3: Add `resume_in_progress_games` to `GameEngine`**

```python
    async def resume_in_progress_games(self) -> None:
        """Called once at bot startup. Resumes timer-driven phases or aborts
        games caught mid-AI-generation."""
        from imposter import db as _db

        games = await _db.get_in_progress_games(self.conn)
        now = self._now()
        for g in games:
            phase = Phase(g.current_phase)
            elapsed = max(0, now - g.phase_started_at)
            if phase is Phase.ANSWERING:
                remaining = self.config.answer_window_s - elapsed
            elif phase is Phase.DISCUSSING:
                remaining = self.config.discussion_s - elapsed
            elif phase is Phase.VOTING:
                remaining = self.config.vote_window_s - elapsed
            elif phase is Phase.REVEAL:
                remaining = 0  # should always advance immediately
            else:
                # GAME_OVER / LOBBY never enter here (different status).
                continue

            # If the phase is WAY past its deadline (more than the full window
            # in the past), we assume the bot crashed during the transition
            # itself (most likely mid-AI-generation) — abandon.
            window = {
                Phase.ANSWERING: self.config.answer_window_s,
                Phase.DISCUSSING: self.config.discussion_s,
                Phase.VOTING: self.config.vote_window_s,
                Phase.REVEAL: 15,
            }[phase]
            if elapsed > 2 * window + 30:
                await self._abort_game(
                    game_id=g.id,
                    reason="Bot was restarted mid-round. Game abandoned.",
                )
                continue

            if remaining <= 0:
                # Deadline already passed — fire transition now.
                await self._on_phase_timeout(game_id=g.id)
            else:
                self._schedule_phase_timer(game_id=g.id, seconds=remaining)
```

- [ ] **Step 4: Run tests — expect PASS**

```bash
pytest tests/test_crash_recovery.py -v
```

Expected: 2 passing.

- [ ] **Step 5: Commit**

```bash
git add imposter/game.py tests/test_crash_recovery.py
git commit -m "Add crash-recovery resume for in-progress games on startup"
```

---

## Task 14: Config + entry point (`config.py` + `bot.py`)

**Files:**
- Modify: `imposter/config.py`
- Create: `imposter/bot.py`

No new tests — this is glue that is exercised by manual end-to-end testing.

- [ ] **Step 1: Rewrite `imposter/config.py`**

```python
"""Environment-loaded runtime configuration."""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    telegram_token: str
    anthropic_api_key: str
    db_path: str
    bot_username: str  # e.g. "imposter_bot", used for deep-link URLs

    @classmethod
    def load(cls) -> "Settings":
        def _req(name: str) -> str:
            val = os.environ.get(name)
            if not val:
                raise RuntimeError(f"env var {name} is required")
            return val

        return cls(
            telegram_token=_req("TELEGRAM_TOKEN"),
            anthropic_api_key=_req("ANTHROPIC_API_KEY"),
            db_path=os.environ.get("DB_PATH", "imposter.db"),
            bot_username=_req("BOT_USERNAME"),
        )
```

- [ ] **Step 2: Create `imposter/bot.py`**

```python
"""Bot entry point.

Wires Telegram (via PTB) + SQLite + LLM adapter + GameEngine, and registers
handlers. Handlers themselves live in handlers.py (added in Tasks 15–16).
"""
from __future__ import annotations

import asyncio
import logging

from imposter import ai, db, game
from imposter.config import Settings

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("imposter.bot")


async def build_application(settings: Settings):
    from telegram.ext import Application

    conn = await db.connect(settings.db_path)
    await db.init_schema(conn)

    llm = ai.ClaudeHaikuAdapter(api_key=settings.anthropic_api_key)
    application = Application.builder().token(settings.telegram_token).build()
    # Event sink + engine are wired up in handlers.register (Task 16).
    from imposter import handlers

    engine = game.GameEngine(
        conn=conn, llm=llm, emit=handlers.build_event_sink(application, settings),
    )
    await engine.resume_in_progress_games()
    handlers.register(application, engine=engine, settings=settings)
    application.bot_data["engine"] = engine
    application.bot_data["conn"] = conn
    return application


async def _run() -> None:
    settings = Settings.load()
    application = await build_application(settings)
    log.info("Imposter bot starting up.")
    # PTB runs its own event loop; use start_polling synchronously.
    async with application:
        await application.start()
        await application.updater.start_polling(drop_pending_updates=True)
        # Run forever.
        try:
            await asyncio.Event().wait()
        finally:
            await application.updater.stop()
            await application.stop()


def main() -> None:
    asyncio.run(_run())


if __name__ == "__main__":
    main()
```

- [ ] **Step 3: Verify the module imports cleanly (no circular imports yet)**

```bash
python -c "import imposter.config"
python -c "from imposter import ai, db, game"
```

Expected: no errors. (Don't import `bot.py` — it imports `handlers` which doesn't exist yet.)

- [ ] **Step 4: Commit**

```bash
git add imposter/config.py imposter/bot.py
git commit -m "Add Settings loader and bot entry-point skeleton"
```

---

## Task 15: Telegram handlers — commands (`handlers.py` — part 1)

**Files:**
- Create: `imposter/handlers.py` (partial — finished in Task 16)

This task adds the command handlers: `/newgame`, `/start` (with token), `/start_game`, `/endgame`, `/leaderboard`. DM text handling and vote callbacks are Task 16.

Design: a single `register(application, engine, settings)` function subscribes the handlers. Each handler is a thin adapter that parses the update, calls an engine method, and catches domain exceptions → friendly replies. The *event sink* (how engine emits map to Telegram sends) lives in `build_event_sink` which Task 16 fills in.

- [ ] **Step 1: Create `imposter/handlers.py` with the command handlers**

```python
"""Telegram → GameEngine adapter. NO game logic lives here.

Two responsibilities:
  1. Parse incoming Telegram updates, invoke engine methods.
  2. Translate engine-emitted Events into outgoing Telegram API calls
     (see build_event_sink — finished in Task 16).
"""
from __future__ import annotations

import logging
from typing import Any

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
)
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from imposter import game as _game
from imposter.config import Settings

log = logging.getLogger("imposter.handlers")


def _chat_is_group(update: Update) -> bool:
    return update.effective_chat.type in ("group", "supergroup")


# ---------- /newgame ----------

async def cmd_newgame(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    eng: _game.GameEngine = ctx.application.bot_data["engine"]
    user = update.effective_user
    chat = update.effective_chat
    try:
        mode = "group" if _chat_is_group(update) else "solo"
        await eng.create_room(
            host_user_id=user.id,
            mode=mode,
            host_display_name=user.first_name or f"user{user.id}",
            group_chat_id=chat.id if mode == "group" else None,
        )
        # BroadcastLobby is emitted by the engine → event sink posts the message.
    except _game.AlreadyInRoom as exc:
        await update.effective_message.reply_text(
            f"You're already in an open room ({exc}). Finish or /endgame first."
        )


# ---------- /start (deep link) ----------

async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    eng: _game.GameEngine = ctx.application.bot_data["engine"]
    user = update.effective_user
    args = ctx.args or []
    if not args:
        await update.effective_message.reply_text(
            "Hi! Add me to a Telegram group and send /newgame to play there,\n"
            "or have a friend send you a game invite link."
        )
        return
    token = args[0]
    try:
        await eng.join_room_by_token(
            invite_token=token,
            user_id=user.id,
            display_name=user.first_name or f"user{user.id}",
        )
    except _game.UnknownRoom:
        await update.effective_message.reply_text("That invite link is invalid.")
    except _game.RoomNotOpen:
        await update.effective_message.reply_text("That game is already closed.")
    except _game.RoomFull:
        await update.effective_message.reply_text("That game is full.")
    except _game.AlreadyInRoom as exc:
        await update.effective_message.reply_text(
            f"You're already in another open room ({exc}). Leave it first."
        )


# ---------- /start_game ----------

async def cmd_start_game(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    eng: _game.GameEngine = ctx.application.bot_data["engine"]
    user = update.effective_user
    # Find the user's open room.
    from imposter import db as _db

    room_id = await _db.find_open_room_for_user(eng.conn, user.id)
    if room_id is None:
        await update.effective_message.reply_text(
            "You're not in a room. Send /newgame first."
        )
        return
    try:
        await eng.begin_game(room_id=room_id, requester_user_id=user.id)
    except _game.NotHost:
        await update.effective_message.reply_text("Only the host can start the game.")
    except _game.RoomNotOpen:
        await update.effective_message.reply_text("This room is already playing or closed.")
    except _game.NotEnoughPlayers as exc:
        await update.effective_message.reply_text(
            f"Need at least {eng.config.min_players} players (have {exc})."
        )


# ---------- /endgame ----------

async def cmd_endgame(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    eng: _game.GameEngine = ctx.application.bot_data["engine"]
    user = update.effective_user
    from imposter import db as _db

    room_id = await _db.find_open_room_for_user(eng.conn, user.id)
    if room_id is None:
        await update.effective_message.reply_text("You're not in a room.")
        return
    room = await _db.get_room(eng.conn, room_id)
    if room.host_user_id != user.id:
        await update.effective_message.reply_text("Only the host can end the room.")
        return
    await eng.close_room(room_id=room_id, reason="Host ended the room.")


# ---------- /leaderboard ----------

async def cmd_leaderboard(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    from imposter import db as _db
    from imposter import scoring as _scoring

    eng: _game.GameEngine = ctx.application.bot_data["engine"]
    user = update.effective_user
    room_id = await _db.find_open_room_for_user(eng.conn, user.id)
    if room_id is None:
        await update.effective_message.reply_text("Join or create a room first.")
        return
    lines = await _scoring.render_leaderboard(eng.conn, room_id=room_id)
    if not lines:
        await update.effective_message.reply_text("No games played yet.")
    else:
        await update.effective_message.reply_text("Leaderboard:\n" + "\n".join(lines))


# ---------- Registration (partial — extended in Task 16) ----------

def register(
    application: Application, *, engine: _game.GameEngine, settings: Settings
) -> None:
    application.add_handler(CommandHandler("newgame", cmd_newgame))
    application.add_handler(CommandHandler("start", cmd_start))
    application.add_handler(CommandHandler("start_game", cmd_start_game))
    application.add_handler(CommandHandler("endgame", cmd_endgame))
    application.add_handler(CommandHandler("leaderboard", cmd_leaderboard))
    # DM text + vote callbacks registered in Task 16.


def build_event_sink(application: Application, settings: Settings):
    """Placeholder — full implementation in Task 16."""
    async def _sink(ev):  # noqa: ARG001
        log.debug("sink received event (no-op in Task 15): %r", ev)
    return _sink
```

- [ ] **Step 2: Verify the module imports**

```bash
python -c "import imposter.handlers"
```

Expected: no error.

- [ ] **Step 3: Commit**

```bash
git add imposter/handlers.py
git commit -m "Add Telegram command handlers: /newgame /start /start_game /endgame /leaderboard"
```

---

## Task 16: DM text + vote callbacks + event translation (`handlers.py` — part 2)

**Files:**
- Modify: `imposter/handlers.py`

- [ ] **Step 1: Add DM-text handler, callback handler, and event-sink implementation**

Append / replace inside `imposter/handlers.py`:

```python
# ---------- DM text ----------

async def dm_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle a plain text DM based on the sender's current game phase."""
    from imposter import db as _db

    eng: _game.GameEngine = ctx.application.bot_data["engine"]
    user = update.effective_user
    text = (update.effective_message.text or "").strip()
    if not text:
        return

    room_id = await _db.find_open_room_for_user(eng.conn, user.id)
    if room_id is None:
        return  # No active room — silently ignore.

    g = await _db.get_active_game_for_room(eng.conn, room_id)
    if g is None:
        return  # Room exists but game not started — ignore.

    phase = _game.Phase(g.current_phase)
    if phase is _game.Phase.ANSWERING:
        try:
            await eng.submit_answer(game_id=g.id, user_id=user.id, text=text)
        except _game.AnswerTooLong:
            await update.effective_message.reply_text(
                f"Too long (cap: {eng.config.char_cap} chars). Please shorten."
            )
        except _game.AlreadySubmitted:
            await update.effective_message.reply_text("Already got your answer this round.")
        except _game.NotInGame:
            pass  # user isn't a slot — ignore.
        except _game.WrongPhase:
            pass
    elif phase is _game.Phase.DISCUSSING:
        # Rebroadcast anonymously (solo mode only; in group mode players talk
        # in the group naturally and we don't need to rebroadcast).
        room = await _db.get_room(eng.conn, room_id)
        if room.mode == "solo":
            await eng.emit(_game.BroadcastDiscussionMessage(
                room_id=room_id, text=f"Anonymous: {text}",
            ))
    else:
        # REVEAL, VOTING, FINAL_REVEAL, GAME_OVER — ignore free text.
        pass


# ---------- Vote callback ----------

async def vote_callback(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    eng: _game.GameEngine = ctx.application.bot_data["engine"]
    q = update.callback_query
    await q.answer()
    data = q.data or ""
    # Expected format: "vote:<game_id>:<slot_index>"
    try:
        _, game_id_s, slot_s = data.split(":")
        game_id = int(game_id_s)
        target_slot = int(slot_s)
    except (ValueError, AttributeError):
        return
    try:
        await eng.submit_vote(
            game_id=game_id, voter_user_id=q.from_user.id, target_slot=target_slot
        )
        await q.edit_message_text("Vote recorded.")
    except _game.WrongPhase:
        await q.edit_message_text("Voting is no longer open.")
    except _game.AlreadyVoted:
        await q.edit_message_text("You already voted.")
    except _game.GameError as exc:
        await q.edit_message_text(f"Couldn't record vote: {exc}")


# ---------- Event sink ----------

def build_event_sink(application: Application, settings: Settings):
    from telegram import constants

    bot = application.bot

    async def _broadcast(room_id: str, text: str) -> None:
        """Send `text` to the right surface for the room (group chat or each player in DM)."""
        from imposter import db as _db

        conn = application.bot_data["conn"]
        room = await _db.get_room(conn, room_id)
        if room is None:
            return
        if room.mode == "group" and room.group_chat_id is not None:
            try:
                await bot.send_message(chat_id=room.group_chat_id, text=text)
            except Exception as exc:  # noqa: BLE001
                log.warning("group send failed: %r", exc)
        else:
            players = await _db.get_players(conn, room_id)
            for p in players:
                try:
                    await bot.send_message(chat_id=p.user_id, text=text)
                except Exception as exc:  # noqa: BLE001
                    log.warning("DM to %d failed: %r", p.user_id, exc)
                    now = int(__import__("time").time())
                    await _db.mark_player_left(conn, room_id, p.user_id, now)

    async def _dm(user_id: int, text: str, buttons=None) -> None:
        reply_markup = None
        if buttons:
            reply_markup = InlineKeyboardMarkup(
                [[InlineKeyboardButton(label, callback_data=cb)] for label, cb in buttons]
            )
        try:
            await bot.send_message(chat_id=user_id, text=text, reply_markup=reply_markup)
        except Exception as exc:  # noqa: BLE001
            log.warning("DM to %d failed: %r", user_id, exc)

    async def _format_link_in_text(text: str) -> str:
        return text.replace("YOUR_BOT", settings.bot_username)

    async def sink(ev) -> None:
        try:
            if isinstance(ev, _game.AskPlayer):
                await _dm(ev.user_id, ev.text, buttons=ev.buttons)
            elif isinstance(ev, _game.BroadcastLobby):
                text = await _format_link_in_text(ev.text)
                await _broadcast(ev.room_id, text)
            elif isinstance(ev, _game.BroadcastReveal):
                lines = [f"Round {ev.round_number} answers:", ""]
                for name, body in ev.answers:
                    lines.append(f"{name}: {body}")
                await _broadcast(ev.room_id, "\n".join(lines))
            elif isinstance(ev, _game.BroadcastDiscussionOpen):
                await _broadcast(
                    ev.room_id,
                    f"Discussion — {ev.duration_s}s. In solo mode, anything you "
                    f"send to me gets rebroadcast anonymously.",
                )
            elif isinstance(ev, _game.BroadcastDiscussionMessage):
                await _broadcast(ev.room_id, ev.text)
            elif isinstance(ev, _game.BroadcastFinal):
                lines = [
                    f"The AI was: {ev.ai_fake_name}",
                    "",
                    f"Correct votes: {', '.join(ev.correct_voter_names) or 'nobody'}",
                    f"Wrong votes: {', '.join(ev.wrong_voter_names) or 'nobody'}",
                    "",
                    "Leaderboard:",
                    *ev.leaderboard_lines,
                ]
                await _broadcast(ev.room_id, "\n".join(lines))
            elif isinstance(ev, _game.BroadcastRoomClosed):
                await _broadcast(ev.room_id, f"Room closed. {ev.text}")
            elif isinstance(ev, _game.AbortGame):
                await _broadcast(ev.room_id, f"⚠️ Game aborted: {ev.reason}")
        except Exception:  # noqa: BLE001
            log.exception("sink handler failed for event %r", ev)

    return sink
```

- [ ] **Step 2: Update the `register` function to install the remaining handlers**

Replace the existing `register` body with:

```python
def register(
    application: Application, *, engine: _game.GameEngine, settings: Settings
) -> None:
    application.add_handler(CommandHandler("newgame", cmd_newgame))
    application.add_handler(CommandHandler("start", cmd_start))
    application.add_handler(CommandHandler("start_game", cmd_start_game))
    application.add_handler(CommandHandler("endgame", cmd_endgame))
    application.add_handler(CommandHandler("leaderboard", cmd_leaderboard))
    # DM text (private chat only).
    application.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND & filters.ChatType.PRIVATE, dm_text)
    )
    # Vote buttons.
    application.add_handler(CallbackQueryHandler(vote_callback, pattern=r"^vote:"))
```

- [ ] **Step 3: Smoke-import**

```bash
python -c "import imposter.handlers; import imposter.bot"
```

Expected: no errors.

- [ ] **Step 4: Run the full test suite — expect ALL PASS**

```bash
pytest -v
```

Expected: all tests across all modules passing.

- [ ] **Step 5: Commit**

```bash
git add imposter/handlers.py
git commit -m "Add DM text + vote callbacks + event-to-Telegram translation"
```

---

## Task 17: Question bank generator script (`scripts/generate_questions.py`)

**Files:**
- Create: `scripts/generate_questions.py`
- Create: `scripts/validate_questions.py`

Offline script — not runtime. Run on a laptop with `ANTHROPIC_API_KEY` set; commit the JSON output.

- [ ] **Step 1: Create `scripts/generate_questions.py`**

```python
"""Offline: (re)generate data/questions.json using Claude Haiku.

Usage:
    export ANTHROPIC_API_KEY=sk-...
    python scripts/generate_questions.py --count 220 --out data/questions.json
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import date
from pathlib import Path

from anthropic import AsyncAnthropic

SEED_EXAMPLES = [
    "If you were a vegetable, which one and why?",
    "What's a small thing that makes you unreasonably happy?",
    "Would you rather always be slightly cold or slightly too warm?",
    "What's the worst superpower you can think of?",
    "What's an opinion you'd never say out loud?",
]

META_PROMPT = """You are writing party-game questions for a social-deduction
Turing-test game. Rules for each question:

STRICT CONSTRAINTS:
- Must be a single sentence, 10–140 characters.
- Must be a general-opinion or hypothetical question — NO single correct answer.
- MUST NOT require shared local knowledge (no "your teacher", "your school",
  "your class", "your country's X", etc.).
- MUST NOT force autobiographical specifics (no "what did you do yesterday",
  "name your first pet", "what's your job").
- Should be answerable with a short casual sentence.
- Should feel fresh — do not duplicate the examples.

Examples of GOOD questions:
{examples}

Produce {count} fresh questions in this style. Output ONLY a JSON array of
strings — no preamble, no wrapping object.
"""


async def _generate_batch(client: AsyncAnthropic, count: int, examples: list[str]) -> list[str]:
    msg = await client.messages.create(
        model="claude-haiku-4-5-20251001",
        max_tokens=4096,
        temperature=1.0,
        system="You output exactly one JSON array of strings, nothing else.",
        messages=[{
            "role": "user",
            "content": META_PROMPT.format(
                count=count,
                examples="\n".join(f"- {e}" for e in examples),
            ),
        }],
    )
    text = "".join(getattr(b, "text", "") for b in msg.content).strip()
    # Strip possible code-fence.
    if text.startswith("```"):
        text = text.strip("`")
        nl = text.find("\n")
        if nl >= 0:
            text = text[nl + 1 :]
        if text.endswith("```"):
            text = text[: -3]
    return json.loads(text)


def _passes_validation(q: str) -> bool:
    import re

    if not (10 <= len(q) <= 140):
        return False
    if q != q.strip():
        return False
    bad = [
        r"\byour (teacher|school|class|parents?|family|dorm|boss|colleague)\b",
        r"\bwhat did you (do|eat) (yesterday|today|last)\b",
        r"\bname your (first|favorite) (pet|teacher|boss)\b",
        r"\bwhat('?s| is) your (name|job|address|age|salary)\b",
    ]
    for p in bad:
        if re.search(p, q, flags=re.I):
            return False
    return True


async def _main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=220, help="target question count")
    parser.add_argument("--out", default="data/questions.json")
    args = parser.parse_args()

    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        print("ANTHROPIC_API_KEY not set", file=sys.stderr)
        return 1

    client = AsyncAnthropic(api_key=api_key)
    collected: list[str] = []
    seen: set[str] = set()
    target = args.count
    # Generate in batches so a single model call doesn't need to produce 220 at once.
    while len(collected) < target:
        batch_size = min(40, target - len(collected) + 10)  # over-request a bit
        print(f"Generating batch of {batch_size} (collected {len(collected)}/{target})...")
        batch = await _generate_batch(client, batch_size, SEED_EXAMPLES[:5])
        for q in batch:
            if not isinstance(q, str):
                continue
            q = q.strip()
            if q in seen:
                continue
            if not _passes_validation(q):
                continue
            seen.add(q)
            collected.append(q)
            if len(collected) >= target:
                break

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(
            {
                "questions": collected,
                "generated_at": date.today().isoformat(),
                "notes": "Generated by scripts/generate_questions.py. Review before shipping.",
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(f"Wrote {len(collected)} questions to {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_main()))
```

- [ ] **Step 2: Create `scripts/validate_questions.py`**

```python
"""Sanity-check data/questions.json. Fails loudly on any violation."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path


def main(path: str) -> int:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    questions = raw.get("questions", [])
    errors: list[str] = []
    seen: set[str] = set()
    bad_patterns = [
        r"\byour (teacher|school|class|parents?|family|dorm|boss|colleague)\b",
        r"\bwhat did you (do|eat) (yesterday|today|last)\b",
        r"\bname your (first|favorite) (pet|teacher|boss)\b",
        r"\bwhat('?s| is) your (name|job|address|age|salary)\b",
    ]
    for i, q in enumerate(questions):
        if not isinstance(q, str):
            errors.append(f"[{i}] not a string: {q!r}")
            continue
        if not (10 <= len(q) <= 140):
            errors.append(f"[{i}] length out of range ({len(q)}): {q}")
        if q != q.strip():
            errors.append(f"[{i}] whitespace: {q!r}")
        if q in seen:
            errors.append(f"[{i}] duplicate: {q}")
        seen.add(q)
        for p in bad_patterns:
            if re.search(p, q, flags=re.I):
                errors.append(f"[{i}] too specific: {q}")
                break

    if errors:
        print(f"{len(errors)} problems:")
        for e in errors:
            print(f"  {e}")
        return 1
    print(f"OK: {len(questions)} questions, all valid.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "data/questions.json"))
```

- [ ] **Step 3: Validate the seed bank**

```bash
python scripts/validate_questions.py data/questions.json
```

Expected: `OK: N questions, all valid.`

- [ ] **Step 4: Commit**

```bash
git add scripts/
git commit -m "Add offline question-bank generator and validator"
```

---

## Task 18: Deployment files + README updates

**Files:**
- Create: `deploy/imposter.service`
- Create: `deploy/README.md`
- Modify: `README.md` (append How-to-run section)

- [ ] **Step 1: Create `deploy/imposter.service`**

```ini
[Unit]
Description=Imposter Telegram bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=imposter
Group=imposter
WorkingDirectory=/opt/imposter
Environment=PYTHONUNBUFFERED=1
EnvironmentFile=/etc/imposter/env
ExecStart=/opt/imposter/.venv/bin/python -m imposter.bot
Restart=on-failure
RestartSec=5
# Hardening
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ReadWritePaths=/var/lib/imposter
ProtectHome=true

[Install]
WantedBy=multi-user.target
```

- [ ] **Step 2: Create `deploy/README.md`**

````markdown
# Deploying Imposter

Target: a small Linux VPS (Hetzner CX11 €5/mo, Oracle Cloud ARM free tier, or similar).

## One-time setup

```bash
# On the VPS
sudo useradd -r -s /bin/false imposter
sudo mkdir -p /opt/imposter /var/lib/imposter /etc/imposter
sudo chown imposter:imposter /var/lib/imposter
```

Clone the repo into `/opt/imposter` and set up the venv:

```bash
sudo -u imposter git clone https://github.com/YOUR/imposter.git /opt/imposter
cd /opt/imposter
sudo -u imposter python3.12 -m venv .venv
sudo -u imposter .venv/bin/pip install -r requirements.txt
sudo -u imposter .venv/bin/pip install -e .
```

Create `/etc/imposter/env`:

```
TELEGRAM_TOKEN=123456:ABC...
ANTHROPIC_API_KEY=sk-ant-...
BOT_USERNAME=your_imposter_bot
DB_PATH=/var/lib/imposter/imposter.db
```

Install and start the service:

```bash
sudo cp deploy/imposter.service /etc/systemd/system/imposter.service
sudo systemctl daemon-reload
sudo systemctl enable --now imposter
sudo journalctl -u imposter -f
```

## Updates

```bash
cd /opt/imposter
sudo -u imposter git pull
sudo systemctl restart imposter
```

## Backups

Add to root's crontab:

```
0 3 * * * sqlite3 /var/lib/imposter/imposter.db ".backup /var/lib/imposter/imposter.db.bak"
```
````

- [ ] **Step 3: Append to the top-level `README.md`**

Append to `README.md`:

```markdown

## Running locally

```bash
git clone https://github.com/YOUR/imposter.git
cd imposter
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'

export TELEGRAM_TOKEN=your-bot-token
export ANTHROPIC_API_KEY=your-anthropic-key
export BOT_USERNAME=your_bot_without_at
export DB_PATH=./imposter.db

python -m imposter.bot
```

## Running tests

```bash
pytest
```

## Deploying to a VPS

See [`deploy/README.md`](deploy/README.md).

## Generating a fresh question bank

```bash
python scripts/generate_questions.py --count 220 --out data/questions.json
python scripts/validate_questions.py data/questions.json
git add data/questions.json && git commit -m "Regenerate question bank"
```

## Project docs

- Design spec: [`docs/superpowers/specs/2026-04-24-imposter-design.md`](docs/superpowers/specs/2026-04-24-imposter-design.md)
- Implementation plan: [`docs/superpowers/plans/2026-04-24-imposter-implementation.md`](docs/superpowers/plans/2026-04-24-imposter-implementation.md)
```

- [ ] **Step 4: Final test run and smoke import**

```bash
pytest -v
python -c "from imposter.bot import main  # noqa: F401"
```

Expected: all tests pass, import succeeds.

- [ ] **Step 5: Commit**

```bash
git add deploy/ README.md
git commit -m "Add systemd unit, deploy runbook, and README usage section"
```

---

## Self-review summary

**Spec coverage:** All 23 "Decisions (locked)" rows map to at least one task. Each of the five design sections in the spec (architecture, components, data model/state machine, full walkthrough, error handling/testing/risks) is implemented in at least one task:
- Architecture & deployment → Tasks 1, 14, 18
- Core components → all 18 tasks collectively; `ai.py` = Task 6, `game.py` = Tasks 7–13, `handlers.py` = Tasks 15–16, `db.py` = Task 2 + extensions, `scoring.py` = Task 12, `content/*` = Tasks 3–5, `config.py/bot.py` = Task 14, `scripts/*` = Task 17, `deploy/*` = Task 18.
- Data model → Task 2 (base schema) + incremental helpers in Tasks 8–12
- State machine → Tasks 7 (types), 11 (transitions + timers), 12 (VOTING → FINAL_REVEAL)
- Full walkthrough → exercised by the integration tests in Tasks 10, 11, 12
- Error handling → Anthropic retries (Task 6), abort path (Task 10), crash recovery (Task 13), player-left-on-send-fail (Task 16 event sink)
- Testing → unit test files across all behavioural tasks; manual dry-run in Task 18

**Placeholder scan:** No "TBD"/"TODO"/"fill in"/"similar to Task N" references in task bodies. All code blocks are complete. Cross-task references (e.g., "Task 11 replaces this body") describe the code being *deferred*, not hand-waved.

**Type consistency:** Method names are stable across tasks:
- `GameEngine.create_room`, `join_room_by_token`, `begin_game`, `submit_answer`, `submit_vote`, `close_room`, `resume_in_progress_games` used consistently.
- `db.insert_room/get_room/get_room_by_token/set_room_status/touch_room`, `insert_player/get_players/mark_player_left/find_open_room_for_user/count_players_in_room`, `insert_game/get_game/get_active_game_for_room/get_in_progress_games/update_game_phase/set_game_status`, `insert_slots/get_slots/mark_slot_kicked`, `insert_rounds/get_rounds/mark_round_revealed`, `insert_answer/get_answers_for_round/get_all_answers_for_game`, `insert_vote/get_votes_for_game`, `upsert_score/get_score_rows` — each introduced with its exact signature, reused unchanged.
- Events (`AskPlayer`, `BroadcastReveal`, etc.) defined in Task 7, referenced by exact name everywhere.

---

## Execution handoff

Plan complete and saved to `docs/superpowers/plans/2026-04-24-imposter-implementation.md`. Two execution options:

**1. Subagent-Driven (recommended)** — I dispatch a fresh subagent per task, review between tasks, fast iteration.

**2. Inline Execution** — Execute tasks in this session using executing-plans, batch execution with checkpoints.

Which approach?
