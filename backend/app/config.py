"""Settings, read from the environment (or the .env file at the repo root)."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

LYZR_API_KEY = os.getenv("LYZR_API_KEY", "")
LYZR_MODEL = os.getenv("LYZR_MODEL") or "anthropic/claude-sonnet-4-5"
# Shown on the sign-in page: anyone with the link can use the demo accounts.
DEMO_PASSWORD = os.getenv("DEMO_PASSWORD") or "tarnfield-demo"
SESSION_SECRET = os.getenv("SESSION_SECRET", "dev-only-secret")
# Render provides postgres://; SQLAlchemy needs the driver named.
DATABASE_URL = (os.getenv("DATABASE_URL") or f"sqlite:///{(ROOT / 'local.db').as_posix()}")
for prefix in ("postgres://", "postgresql://"):
    if DATABASE_URL.startswith(prefix):
        DATABASE_URL = "postgresql+psycopg://" + DATABASE_URL[len(prefix):]
DAILY_RUN_CAP = int(os.getenv("DAILY_RUN_CAP", "120"))
SEED_ON_START = os.getenv("SEED_ON_START", "1") == "1"
PRODUCTION = os.getenv("RENDER") == "true"
SAMPLES_DIR = ROOT / "samples"
FRONTEND_DIR = ROOT / "frontend" / "dist"
