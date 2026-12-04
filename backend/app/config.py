"""Settings read from .env. Keys live here, never in code (plan: How to deploy, Step 1 and Step 2.4)."""
import os
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BACKEND_DIR / ".env")
load_dotenv(BACKEND_DIR.parent / ".env")


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


class Settings:
    # Model: local Qwen3-VL on Ollama for every agent (plan: Free-first stack)
    MODEL_PROVIDER = os.getenv("MODEL_PROVIDER", "ollama")
    OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen3-vl:8b")
    OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
    OLLAMA_TIMEOUT = _int("OLLAMA_TIMEOUT", 300)

    # Fallback: switch ONLY the Scout's model to a paid model if the 20-screenshot test fails
    SCOUT_PROVIDER = os.getenv("SCOUT_PROVIDER", "")  # "" = same as MODEL_PROVIDER; "anthropic" = paid
    SCOUT_MODEL = os.getenv("SCOUT_MODEL", "")  # e.g. claude-haiku-5-5
    ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")

    # Supercell API (free key from developer.clashofclans.com)
    COC_API_TOKEN = os.getenv("COC_API_TOKEN", "")
    COC_API_URL = os.getenv("COC_API_URL", "https://api.clashofclans.com/v1")

    # Cost limits: with no per-call cost the limit is time and tokens
    MAX_REVISION_LOOPS = min(_int("MAX_REVISION_LOOPS", 2), 2)  # plan caps it at 2
    RUN_TIME_BUDGET_S = _float("RUN_TIME_BUDGET_S", 600)
    RUN_TOKEN_BUDGET = _int("RUN_TOKEN_BUDGET", 60000)

    # Scout
    SCOUT_CONFIRM_THRESHOLD = _float("SCOUT_CONFIRM_THRESHOLD", 0.75)
    BLUR_THRESHOLD = _float("BLUR_THRESHOLD", 60.0)  # Laplacian variance below this = blurry
    MIN_IMAGE_SIDE = _int("MIN_IMAGE_SIDE", 600)

    # Storage: SQLite and local disk by default
    DATA_DIR = Path(os.getenv("DATA_DIR", BACKEND_DIR / "data"))
    DB_PATH = Path(os.getenv("DB_PATH", DATA_DIR / "bot.sqlite3"))
    UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", DATA_DIR / "uploads"))
    TEMPLATE_DIR = Path(os.getenv("TEMPLATE_DIR", BACKEND_DIR / "app" / "vision_templates"))
    GAME_DATA_FILE = Path(os.getenv("GAME_DATA_FILE", BACKEND_DIR / "app" / "gamedata" / "game_data_v1.json"))
    ATTACK_STYLES_FILE = Path(os.getenv("ATTACK_STYLES_FILE", BACKEND_DIR / "app" / "gamedata" / "attack_styles.json"))

    # Alerts: browser notifications by default; Telegram / Discord optional
    TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
    TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
    DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL", "")
    ALERT_POLL_SECONDS = _int("ALERT_POLL_SECONDS", 30)

    CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",") if o.strip()]


settings = Settings()
settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
settings.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
