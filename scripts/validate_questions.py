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
