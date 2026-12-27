"""Central repository-root path definitions for the src/ package layout."""
from pathlib import Path

# Climb two levels from src/zamp_ap/paths.py -> src/zamp_ap -> src -> Zamp-AP root
# so runtime assets and local config resolve identically regardless of working directory.
ROOT = Path(__file__).resolve().parents[2]
STATIC_DIR = ROOT / 'static'
TEMPLATES_DIR = ROOT / 'templates'
SAMPLES_DIR = ROOT / 'samples'
ENV_FILE = ROOT / '.env'
SECRET_FILE = ROOT / '.secret'
DEFAULT_DB = ROOT / 'review.sqlite'
