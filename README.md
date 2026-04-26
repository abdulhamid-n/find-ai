# Find AI

<p align="center">
  <img src="avatar.png" alt="Find AI Bot avatar" width="180">
</p>

<p align="center">
  <a href="https://t.me/findaibot"><b>@findaibot</b></a> on Telegram
</p>

A multiplayer Turing-test party game. Find the AI hiding among your friends — like Among Us, but the impostor is an LLM and the evidence is how it writes.

<p align="center">
  <img src="assets/tutorial/01.png" alt="Game intro slide" width="320">
  <img src="assets/tutorial/06.png" alt="Voting and scoring slide" width="320">
</p>

## How it works

You and at least 3 friends join a room (DM the bot, or add it to a group). Everyone gets the same question privately each round and has 45 seconds to type an answer. One of you is secretly an AI generating its answer alongside yours, sees what humans wrote, and tries to blend in.

After all answers are revealed under random fake names, you discuss for 45 seconds and then vote on who you think is the AI. Vote correctly = +1 point. Repeat for as many rounds as the host picked (3 / 5 / 7 / 10), then a final reveal + leaderboard.

## Features

- **Two ways to play:** add the bot to a Telegram group, or share an invite link from a DM-mode room.
- **8 question themes:** Light, What If, Hot Takes, Absurd, Confess, Games, Nostalgia, Deep — host picks per room.
- **Configurable rounds:** 3, 5, 7, or 10 per game.
- **Per-round voting** with score accumulation across rounds.
- **Live answer countdown** that ticks down in your DM and stays visible after you submit.
- **Auto-close idle rooms** (10 min for solo lobbies, 30 min for 2–3 players, 60 min for 4+).
- **Pluggable LLM:** OpenRouter (default — Sonnet 4.6), Anthropic, or Google Gemini.
- **Crash-safe** game state with SQLite + on-restart resume.

## Running locally

```bash
git clone https://github.com/abdulhamid-n/find-ai.git
cd find-ai
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'

cp .env.example .env
# Edit .env with your TELEGRAM_TOKEN, BOT_USERNAME, and an LLM key
# (OPENROUTER_API_KEY recommended).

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

## Tech stack

Python 3.12 · `python-telegram-bot` · SQLite · OpenRouter / Anthropic / Google Gemini · `openai` / `anthropic` / `google-genai` SDKs.
