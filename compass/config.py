"""Settings for Compass. Secrets come from the environment (a local .env file), never
from code: TRANSPORT_VIC_API_KEY for the live train feeds and GEMINI_API_KEY for the LLM."""
import os
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
TZ = ZoneInfo("Australia/Melbourne")


def load_env(path=None):
    """Read KEY=value lines from .env into the environment (without overriding).
    Kept tiny on purpose: no extra dependency for something this simple."""
    path = Path(path or ROOT / ".env")
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def data_dir():
    path = Path(os.environ.get("COMPASS_DATA_DIR", ROOT / "data"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def timetable_path():
    return data_dir() / "timetable.db"


def secret(name):
    """A secret from the environment, or None. Never logged or echoed."""
    value = os.environ.get(name, "").strip()
    return value or None
