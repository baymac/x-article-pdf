from pathlib import Path

# Project root (where pyproject.toml lives)
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

# Auth directory for saved browser sessions
AUTH_DIR = PROJECT_ROOT / "auth"
X_BROWSER_STATE_PATH = AUTH_DIR / "x_browser_state.json"
OUT_DIR = PROJECT_ROOT / "out"

# Timing
PAGE_LOAD_TIMEOUT_MS = 15_000
X_LOGIN_TIMEOUT_MS = 120_000  # 2 minutes for manual login

# Browser
BRAVE_PATH = "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"
