"""
Typed settings read from environment variables (.env in local dev).

Inputs:   .env / environment
Outputs:  `settings` singleton
Tests:    tests/test_config.py, tests/test_health.py
Design:   docs/design.md §10.2, §11; docs/decisions/0002-groq-llm-for-prototype.md
Status:   done (see docs/file-ownership.md)
"""

from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent


class Settings(BaseSettings):
    # Absolute paths, so the repo-root .env is read whether the app starts from the root or from backend/.
    # Later files win; real environment variables beat both (docker compose, CI, tests).
    model_config = SettingsConfigDict(env_file=(REPO_ROOT / ".env", BACKEND_DIR / ".env"), extra="ignore")

    env: str = "local"
    # SQLite needs no server (local dev); docker compose overrides this with PostgreSQL.
    database_url: str = "sqlite:///./var/copilot.db"
    storage_backend: str = "local"          # local | s3
    storage_root: str = "./var/storage"     # used when storage_backend=local
    s3_bucket: str = ""
    s3_kms_key_id: str = ""                 # empty: the bucket's default KMS key
    max_upload_mb: int = 100                # file safety size limit (design §4.1)
    queue_backend: str = "inline"           # inline | sqs
    sqs_queue_url: str = ""
    llm_provider: str = "mock"              # mock | groq | bedrock | openai
    llm_model_id: str = ""                  # bedrock / openai
    # Groq (decision 0002): Public documents only, enforced in llm/router.py. Model IDs come from .env.
    groq_api_key: SecretStr = SecretStr("")
    groq_base_url: str = "https://api.groq.com/openai/v1"
    llm_text_model: str = ""                # strict json_schema
    llm_vision_model: str = ""              # json_object, max 3 images per request
    openai_api_key: SecretStr = SecretStr("")   # Public documents only (enforced in llm/router.py)
    llm_price_in_per_mtok: str = ""         # USD per million input tokens, for the call log; empty: not priced
    llm_price_out_per_mtok: str = ""        # USD per million output tokens
    aws_region: str = "ap-south-1"
    snapshot_stale_hours: int = 24
    exposure_max_age_days: int = 31     # older exposure snapshot: limits are Manual review (design §8.1)
    policy_overlay: str | None = None   # private YAML of the bank's policy values (s7_policy/loader.py); not in git
    rating_max_age_days: int = 365      # older credit rating: R1 is Manual review (design §8 R1)
    decimal_precision: int = 28


settings = Settings()
