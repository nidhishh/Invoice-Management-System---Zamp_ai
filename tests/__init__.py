"""Test package bootstrap so `python -m unittest discover -s tests` resolves src/."""
import sys
from pathlib import Path

# Add <repo>/src to sys.path before any test module imports zamp_ap.*
SRC = str(Path(__file__).resolve().parent.parent / 'src')
if SRC not in sys.path:
    sys.path.insert(0, SRC)
