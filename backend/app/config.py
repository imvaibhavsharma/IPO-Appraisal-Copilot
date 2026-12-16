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
    llm_provider: str = "mock"              # local | azure_openai | none | groq | openai | bedrock | mock (decision 0004)
    llm_model_id: str = ""                  # openai
    # Groq (decision 0002): Public documents only, enforced in llm/router.py. Model IDs come from .env.
    groq_api_key: SecretStr = SecretStr("")
    groq_base_url: str = "https://api.groq.com/openai/v1"
    llm_text_model: str = ""                # strict json_schema
    llm_vision_model: str = ""              # json_object, max 3 images per request
    openai_api_key: SecretStr = SecretStr("")   # Public documents only (enforced in llm/router.py)
    # Local (decision 0004): a self-hosted open-weight model behind an OpenAI-compatible endpoint (Ollama, vLLM).
    local_llm_base_url: str = "http://localhost:11434/v1"   # Ollama's default
    local_llm_api_key: SecretStr = SecretStr("")            # optional (vLLM --api-key)
    local_llm_text_model: str = ""
    local_llm_vision_model: str = ""                         # empty: no vision cross-check
    local_llm_timeout: float = 600.0                         # seconds: a small model on a CPU is slow
    local_llm_max_tokens: int = 1024                         # cap per answer: a small model can run on without end
    # Azure OpenAI in the bank's own tenant (decision 0004): configuration only in the prototype.
    azure_openai_endpoint: str = ""                          # https://<resource>.openai.azure.com
    azure_openai_api_key: SecretStr = SecretStr("")
    azure_openai_api_version: str = "2024-10-21"             # structured outputs
    azure_openai_text_deployment: str = ""
    azure_openai_vision_deployment: str = ""                 # empty: no vision cross-check
    azure_openai_timeout: float = 120.0
    # Amazon Bedrock (decision 0004): optional, for a deployment on AWS; configuration only in the prototype.
    # Credentials come from the default AWS chain, never from a setting here.
    bedrock_region: str = "ap-south-1"                       # global endpoint: see llm/providers/bedrock.py
    bedrock_text_model: str = "anthropic.claude-opus-5-5"
    bedrock_vision_model: str = ""                           # empty: no vision cross-check
    bedrock_timeout: float = 120.0
    llm_price_in_per_mtok: str = ""         # USD per million input tokens, for the call log; empty: not priced
    llm_price_out_per_mtok: str = ""        # USD per million output tokens
    aws_region: str = "ap-south-1"
    snapshot_stale_hours: int = 24
    exposure_max_age_days: int = 31     # older exposure snapshot: limits are Manual review (design §8.1)
    policy_overlay: str | None = None   # private YAML of the bank's policy values (s7_policy/loader.py); not in git
    rating_max_age_days: int = 365      # older credit rating: R1 is Manual review (design §8 R1)
    decimal_precision: int = 28


settings = Settings()
