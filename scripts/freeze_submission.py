#!/usr/bin/env python3
"""Freeze the validated root controller as a single-file submission snapshot."""

from __future__ import annotations

import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "bot.py"
OUTPUT_DIR = ROOT / "submission"
OUTPUT_BOT = OUTPUT_DIR / "bot.py"
MANIFEST = OUTPUT_DIR / "SHA256SUMS.txt"


def main() -> int:
    if not SOURCE.is_file():
        raise FileNotFoundError(f"Controller not found: {SOURCE}")
    source_bytes = SOURCE.read_bytes()
    digest = hashlib.sha256(source_bytes).hexdigest()
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_BOT.write_bytes(source_bytes)
    if OUTPUT_BOT.read_bytes() != source_bytes:
        raise RuntimeError("Frozen submission does not exactly match root bot.py.")
    MANIFEST.write_text(f"{digest}  bot.py\n", encoding="utf-8")
    print(f"Frozen controller: {OUTPUT_BOT}")
    print(f"SHA-256: {digest}")
    print("The submission snapshot is byte-for-byte identical to root bot.py.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
