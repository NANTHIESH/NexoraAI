"""Make the project root importable so tests can import `scripts.*`."""

import os
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# tests use temporary databases, so a random password per run is enough
os.environ.setdefault("NEXORA_DEMO_PASSWORD", secrets.token_hex(12))
