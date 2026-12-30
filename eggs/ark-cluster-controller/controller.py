#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Start file for Pterodactyl. The program itself is in the app folder."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent / "app"))
try:
    from ark_controller import main
except ModuleNotFoundError as exc:
    if not (exc.name or "").startswith("ark_"):
        raise
    raise SystemExit(f"The app folder is missing or incomplete ({exc.name}). No map was touched. "
                     "Use Settings > Reinstall Server; configuration and keys are kept.") from None

if __name__ == "__main__":
    main()
