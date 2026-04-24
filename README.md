# Imposter

Multiplayer Turing-test party game. Find the AI hiding among the human players — like Among Us, but the impostor is an LLM and the evidence is how it writes.

## How it works

Everyone in the room answers the same set of questions. When answers are revealed, players vote on which responses sound most AI-ish. The AI is trying to pass as human; the humans are trying to out it.

## Rules so far

- Minimum 4 players.
- Every player gets a random, unchangeable display name. No one picks their own — this closes a leak channel where the AI might otherwise tip its hand with an odd name choice.
- The AI is given a culturally-appropriate name that fits the lobby, so it doesn't stand out.
- The host generates an invite link; others join through it.
- Everyone votes each round.

## AI model (undecided)

- Gemini 3.1 Flash Lite
- Claude (tier TBD)

## Open questions for planning

- Round structure: single vote, or multi-round elimination like Among Us?
- Where do questions come from — pre-written bank, LLM-generated per game, or mix?
- Answer time limits, and how we pace the AI so it doesn't answer too fast or too slow.
- Scoring and win conditions for both sides.
- Platform: web, Telegram bot, Discord bot, native?
- Anti-cheat: what stops a human from secretly using their own LLM to answer?
- Always one AI, or scales with lobby size?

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
