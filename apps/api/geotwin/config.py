"""Runtime configuration. Everything is overridable through GEOTWIN_* environment variables."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="GEOTWIN_", env_file=".env", extra="ignore")

    env: str = "development"
    database_url: str = "postgresql+psycopg://geotwin:geotwin@localhost:55432/geotwin"
    broker_url: str = "redis://localhost:56379/0"
    storage_root: Path = Path("data/storage")
    # Runs jobs inline in the API process. Only meant for tests.
    jobs_eager: bool = False

    allow_registration: bool = True
    # New organizations start with a small real example project.
    example_project: bool = True
    session_hours: int = 12
    cookie_secure: bool = False
    cors_origins: list[str] = Field(default_factory=list)

    max_upload_bytes: int = 5 * 1024**3
    max_chunk_bytes: int = 16 * 1024**2
    max_attachment_bytes: int = 50 * 1024**2
    max_archive_bytes: int = 10 * 1024**3
    max_archive_files: int = 20_000
    max_archive_ratio: int = 200
    max_points: int = 200_000_000
    max_vector_features: int = 2_000_000
    job_soft_time_limit: int = 3 * 3600

    login_attempts_per_minute: int = 10
    api_requests_per_minute: int = 6000

    # Web hosts that map services may use. The gateway allows the browser the same hosts.
    map_hosts: str = "tile.openstreetmap.org tiles.maps.eox.at geodienste.sachsen.de"
    # Optional commercial context maps. The browser needs these keys, so restrict them by website.
    google_maps_key: str | None = None
    cesium_ion_token: str | None = None

    # Optional LLM (OpenAI-compatible, e.g. local Ollama). Off unless both are set by the operator.
    llm_base_url: str | None = None
    llm_model: str | None = None
    llm_api_key: str | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
