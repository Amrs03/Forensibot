"""Settings, read from environment variables and an optional .env file. No secrets live in code."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Shown wherever the app says the API key is missing.
KEY_HELP = "Don't have an API key? Text 0788802171 on WhatsApp to get one."


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.split(" #")[0].strip().strip('"').strip("'")
        os.environ.setdefault(key.strip(), value)


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


@dataclass
class Settings:
    api_key: str = ""
    model: str = "claude-sonnet-5-5"
    output_dir: Path = field(default_factory=lambda: ROOT / "out")
    specialist_min_score: int = 60      # >= this -> specialist review
    recapture_max_score: int = 30       # <  this -> re-capture; in between -> manual review
    max_quality_attempts: int = 2       # first score + one retry after preprocessing
    max_revisions: int = 2              # reviewer rejections before escalation to a person
    max_model_calls: int = 40
    max_files: int = 40
    max_file_mb: int = 25
    min_side_px: int = 200
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = "forensibot@localhost"
    access_code: str = ""               # web UI: required if set
    daily_run_cap: int = 50             # web UI: runs per day

    @property
    def db_path(self) -> Path:
        return self.output_dir / "forensibot.db"

    @classmethod
    def load(cls) -> "Settings":
        _load_dotenv(ROOT / ".env")
        s = cls(
            api_key=os.environ.get("ANTHROPIC_API_KEY", ""),
            model=os.environ.get("FORENSIBOT_MODEL", "claude-sonnet-5-5"),
            output_dir=Path(os.environ.get("FORENSIBOT_OUTPUT_DIR", str(ROOT / "out"))),
            specialist_min_score=_int("FORENSIBOT_SPECIALIST_MIN_SCORE", 60),
            recapture_max_score=_int("FORENSIBOT_RECAPTURE_MAX_SCORE", 30),
            max_quality_attempts=_int("FORENSIBOT_MAX_QUALITY_ATTEMPTS", 2),
            max_revisions=_int("FORENSIBOT_MAX_REVISIONS", 2),
            max_model_calls=_int("FORENSIBOT_MAX_MODEL_CALLS", 40),
            max_files=_int("FORENSIBOT_MAX_FILES", 40),
            max_file_mb=_int("FORENSIBOT_MAX_FILE_MB", 25),
            smtp_host=os.environ.get("SMTP_HOST", ""),
            smtp_port=_int("SMTP_PORT", 587),
            smtp_user=os.environ.get("SMTP_USER", ""),
            smtp_password=os.environ.get("SMTP_PASSWORD", ""),
            smtp_from=os.environ.get("SMTP_FROM", "forensibot@localhost"),
            access_code=os.environ.get("FORENSIBOT_ACCESS_CODE", ""),
            daily_run_cap=_int("FORENSIBOT_DAILY_RUN_CAP", 50),
        )
        s.output_dir.mkdir(parents=True, exist_ok=True)
        return s
