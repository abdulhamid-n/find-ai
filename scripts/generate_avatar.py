"""One-off: generate a Telegram bot avatar via Gemini image models.

Usage:
    python scripts/generate_avatar.py --out avatar.png

Tries a list of candidate model IDs (Gemini image gen has been renamed a few
times — Nano Banana, Nano Banana 2, etc.) and uses whichever one is enabled
on the API key. Prints which model worked.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path


PROMPT = (
    "A friendly cartoon detective character with one human eye and one glowing "
    "robot eye, holding a magnifying glass over a chat speech bubble. Bold flat "
    "colors, soft purple and warm yellow palette. Centered subject on a clean "
    "background, no text, no letters. Square aspect ratio. Designed to be "
    "cropped to a circle and shown at small sizes — keep the silhouette readable. "
    "Playful, inviting, party-game vibe. Not photorealistic."
)

CANDIDATE_MODELS = [
    "gemini-3-pro-image-preview",   # Nano Banana 2 (most likely)
    "gemini-3-pro-image",
    "gemini-3-flash-image",
    "gemini-2.5-flash-image",       # Nano Banana 1, known-stable fallback
    "gemini-2.5-flash-image-preview",
]


def _extract_image_bytes(response) -> bytes | None:
    """Pull the first inline_data image payload out of a generate_content response."""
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
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="avatar.png")
    parser.add_argument(
        "--model",
        default=None,
        help="Force a specific model ID instead of trying the candidate list.",
    )
    args = parser.parse_args()

    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        # Fall back to .env in cwd.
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
    models_to_try = [args.model] if args.model else CANDIDATE_MODELS

    last_error: Exception | None = None
    for model_id in models_to_try:
        print(f"Trying model: {model_id}")
        try:
            response = client.models.generate_content(
                model=model_id,
                contents=PROMPT,
                config=types.GenerateContentConfig(
                    response_modalities=["IMAGE"],
                ),
            )
        except Exception as exc:
            print(f"  -> failed: {exc!r}")
            last_error = exc
            continue

        img_bytes = _extract_image_bytes(response)
        if img_bytes is None:
            print(f"  -> no image in response (model returned text only)")
            continue

        out = Path(args.out)
        out.write_bytes(img_bytes)
        print(f"OK: wrote {len(img_bytes)} bytes to {out.resolve()} (model: {model_id})")
        return 0

    print(f"All candidate models failed. Last error: {last_error!r}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
