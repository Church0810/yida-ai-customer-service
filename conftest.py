"""Check isolation before pytest loads test modules and their app imports."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / 'scripts'))
from acceptance_guard import require_isolated_database

require_isolated_database()
