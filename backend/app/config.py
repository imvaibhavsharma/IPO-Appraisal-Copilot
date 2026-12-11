"""
Typed settings read from environment variables (.env in local dev).

Inputs:   .env / environment
Outputs:  `settings` singleton
Tests:    tests/test_health.py
Design:   docs/design.md §10.2, §11
Status:   done (see docs/file-ownership.md)
"""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    env: str = "local"
    # SQLite needs no server (local dev); docker compose overrides this with PostgreSQL.
    database_url: str = "sqlite:///./var/copilot.db"
    storage_backend: str = "local"          # local | s3
    storage_root: str = "./var/storage"     # used when storage_backend=local
    s3_bucket: str = ""
    queue_backend: str = "inline"           # inline | sqs
    sqs_queue_url: str = ""
    llm_provider: str = "mock"              # mock | bedrock | openai
    llm_model_id: str = ""
    openai_api_key: str = ""                # Public documents only (enforced in llm/router.py)
    aws_region: str = "ap-south-1"
    snapshot_stale_hours: int = 24
    decimal_precision: int = 28


settings = Settings()
