from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

# City centers computed as the mean lat/lng of the 20 restaurants per city in the dataset.
CITY_CENTERS: dict[str, tuple[float, float]] = {
    "Bengaluru": (12.96801, 77.58710),
    "Chennai": (13.06893, 80.27467),
    "Delhi": (28.62248, 77.21457),
    "Hyderabad": (17.38923, 78.48036),
    "Mumbai": (19.05897, 72.87822),
    "Pune": (18.51159, 73.87447),
}


def find_dataset_dir() -> Path:
    """Locate the unzipped Twiggy Genie dataset directory under data/."""
    candidates = [
        BASE_DIR / "data" / "twiggy_genie_v1",
        BASE_DIR / "data",
    ]
    for path in candidates:
        if (path / "restaurants.json").is_file() and (path / "dishes.json").is_file():
            return path
    raise FileNotFoundError(
        "Dataset not found. Expected restaurants.json and dishes.json in data/ or data/twiggy_genie_v1/."
    )


class Settings:
    def __init__(self) -> None:
        self.database_url: str = os.getenv("DATABASE_URL", "").strip()
        self.llm_api_key: str = os.getenv("LLM_API_KEY", "").strip()
        self.llm_model: str = os.getenv("LLM_MODEL", "gemini-2.5-flash").strip()
        self.app_url: str = os.getenv("APP_URL", "http://localhost:8000").strip().rstrip("/")
        self.session_secret: str = os.getenv("SESSION_SECRET", "").strip()
        self.session_cookie_name: str = "twiggy_session"
        self.session_max_age_seconds: int = 60 * 60 * 24 * 7  # 7 days

    @property
    def llm_provider(self) -> str:
        """Infer provider from model name or key prefix."""
        model = self.llm_model.lower()
        key = self.llm_api_key
        if key.startswith("gsk_") or any(
            tok in model for tok in ("llama", "mixtral", "qwen", "deepseek", "gemma2")
        ):
            return "groq"
        return "gemini"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
