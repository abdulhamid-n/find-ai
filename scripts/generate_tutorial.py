"""Generate tutorial slide images via Gemini image gen.

Runs once, writes 6 slides to assets/tutorial/. Same model + style as
generate_avatar.py for visual continuity. Slides intentionally have NO TEXT
in the image — captions ship as message text so we can edit copy without
re-rendering.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path


STYLE_BASE = (
    "Cartoon illustration in the same visual style as a friendly mascot: "
    "bold flat colors, soft purple and warm yellow palette, clean cream "
    "background with thin black outlines, sticker-art aesthetic. "
    "Square 1:1 composition, subject centered with breathing room. "
    "NO text, NO letters, NO numbers anywhere in the image. "
    "Playful, party-game energy. Suitable as a tutorial illustration."
)

SLIDES = [
    # 01 — Intro: a group of friends with one secret AI in the middle
    "A small circle of four friendly cartoon humans sitting in a loose group as if "
    "around a campfire or table, smiling, leaning in. One of them — subtly placed in "
    "the middle — has glowing robotic eyes and faintly visible circuit-board patterns "
    "on its skin, hinting it is secretly an AI in disguise. The others appear ordinary. "
    "A single tilted question mark hovers above the whole scene. " + STYLE_BASE,

    # 02 — Two ways to start: group vs solo (the user's added slide)
    "A split-panel composition (left half / right half). LEFT: the friendly detective "
    "mascot character standing in front of a Telegram-style group chat window with "
    "multiple cartoon people inside, indicating the bot has joined a group. RIGHT: the "
    "same mascot character in a one-on-one chat bubble with a single person, holding up "
    "a glowing chain-link icon symbolizing a shareable invite link. Both halves equally "
    "balanced. " + STYLE_BASE,

    # 03 — Lobby: invite friends, fill 4+ slots
    "Four cartoon characters (different hairstyles and colors, all friendly) standing "
    "in a row as if entering a room together, with a bouncer-style mascot detective "
    "checking them in at a velvet rope. Above them, four glowing circle badges floating "
    "as if marking 'seats' being filled. Energetic, party-arrival vibe. " + STYLE_BASE,

    # 04 — Answer phase: each player gets a private question on their phone
    "Three cartoon characters each looking at their own phone screen, each phone "
    "displaying a glowing speech bubble with a tilted question mark inside. The "
    "characters are physically separated as if each is in their own corner, emphasizing "
    "PRIVATE answering. A small countdown clock graphic (without numbers) hovers "
    "between them suggesting limited time. " + STYLE_BASE,

    # 05 — Reveal & discuss: anonymous answers shown side-by-side, group debating
    "A central chalkboard or cork-board surface displaying five floating speech bubbles "
    "of different colors arranged in a row, each bubble blank but with a small generic "
    "tag underneath shaped like a name-card (no readable text). Around the board, four "
    "cartoon characters lean in animated discussion, gesturing at the bubbles, "
    "argumentative and playful. Detective mascot off to one side observing. " + STYLE_BASE,

    # 06 — Vote & score: tap to accuse, AI revealed, trophy
    "Center: a large rounded button with a glowing fingerprint icon being pressed by a "
    "cartoon hand. Above the button, the AI character from slide 1 has its disguise "
    "peeled back revealing it as a robot, looking surprised. To the side, a small "
    "trophy icon with confetti, and a bar-chart-style ranking with three abstract "
    "podium tiers (no numbers, no text). Triumphant, game-show vibe. " + STYLE_BASE,
]

CANDIDATE_MODELS = [
    "gemini-3-pro-image-preview",
    "gemini-3-pro-image",
    "gemini-3-flash-image",
    "gemini-2.5-flash-image",
    "gemini-2.5-flash-image-preview",
]


def _extract_image_bytes(response) -> bytes | None:
    for cand in getattr(response, "candidates", []) or []:
        content = getattr(cand, "content", None)
        if content is None:
            continue
        for part in getattr(content, "parts", []) or []:
            inline = getattr(part, "inline_data", None)
            if inline is not None and getattr(inline, "data", None):
                return inline.data
    return None


def main() -> int:
    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        try:
            from dotenv import load_dotenv
            load_dotenv()
            api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        except ImportError:
            pass
    if not api_key:
        print("Need GEMINI_API_KEY or GOOGLE_API_KEY in env or .env", file=sys.stderr)
        return 1

    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)
    out_dir = Path("assets/tutorial")
    out_dir.mkdir(parents=True, exist_ok=True)

    # Lock in the model from the first successful slide so all 6 are visually consistent.
    locked_model: str | None = None

    for i, prompt in enumerate(SLIDES, start=1):
        out_path = out_dir / f"{i:02d}.png"
        print(f"\n[slide {i}/{len(SLIDES)}] -> {out_path}")

        models_to_try = [locked_model] if locked_model else CANDIDATE_MODELS
        success = False
        for model_id in models_to_try:
            print(f"  model: {model_id}")
            try:
                response = client.models.generate_content(
                    model=model_id,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_modalities=["IMAGE"],
                    ),
                )
            except Exception as exc:
                print(f"    failed: {exc!r}")
                continue
            img = _extract_image_bytes(response)
            if img is None:
                print("    no image in response")
                continue
            out_path.write_bytes(img)
            print(f"    wrote {len(img)} bytes")
            if locked_model is None:
                locked_model = model_id
                print(f"    -> locking model: {locked_model}")
            success = True
            break

        if not success:
            print(f"  FAILED slide {i}")
            return 1

        # Be polite to the API.
        time.sleep(1.0)

    print(f"\nAll {len(SLIDES)} slides generated in {out_dir.resolve()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
