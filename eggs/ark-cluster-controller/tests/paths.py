"""Make the source importable, whichever test file runs first."""
import pathlib
import sys

EGG = pathlib.Path(__file__).resolve().parents[1]
APP = EGG / "app"
for folder in (EGG, APP):  # app last, so it is searched first
    if str(folder) in sys.path:
        sys.path.remove(str(folder))
    sys.path.insert(0, str(folder))
