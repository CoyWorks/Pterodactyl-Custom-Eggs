#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Start file for the guided setup: python3 ark_setup.py. The program itself is in the app folder."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent / "app"))
from ark_setup import main  # app/ark_setup.py; this file runs as __main__

if __name__ == "__main__":
    main()
