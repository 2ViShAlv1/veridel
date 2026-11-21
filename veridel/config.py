from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path


def _load_dotenv(path: Path = Path(".env")) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


@dataclass(frozen=True)
class Settings:
    db_dsn: str
    chaicart_pg_dsn: str
    mongo_url: str
    s3_url: str
    s3_key: str
    s3_secret: str
    crm_url: str
    helpdesk_url: str
    data_dir: Path
    llm_provider: str  # rules-only | ollama-local | claude
    claude_model: str
    ollama_url: str
    ollama_model: str
    hash_salt: str
    fernet_key: str
    smtp_host: str
    smtp_port: int
    test_mode: bool  # log every LLM prompt in full (used by the no-raw-value test and the eval)
    llm_plan: str = "auto"    # LLM plan drafting: auto (Claude only) | on | off
    llm_fields: str = "auto"  # LLM field classification: auto (Claude only) | on | off. See eval/results/discovery_ablation.md
    log_retention_days: int = 365  # DPDP Rules 8(3)
    backup_rotation_days: int = 30
    s3_buckets: tuple[str, ...] = field(default=("kyc", "analytics", "invoices"))


@lru_cache
def settings() -> Settings:
    _load_dotenv()
    e = os.environ.get
    return Settings(
        db_dsn=e("VERIDEL_DB_DSN", "postgresql+psycopg://veridel:veridel@localhost:55432/veridel"),
        chaicart_pg_dsn=e("CHAICART_PG_DSN", "postgresql://veridel:veridel@localhost:55432/chaicart"),
        mongo_url=e("CHAICART_MONGO_URL", "mongodb://localhost:57017"),
        s3_url=e("CHAICART_S3_URL", "http://localhost:58333"),
        s3_key=e("S3_ACCESS_KEY", "veridel"),
        s3_secret=e("S3_SECRET_KEY", "veridel-secret"),
        crm_url=e("CRM_URL", "http://localhost:58101"),
        helpdesk_url=e("HELPDESK_URL", "http://localhost:58102"),
        data_dir=Path(e("DATA_DIR", "demo/data")),
        llm_provider=e("VERIDEL_LLM_PROVIDER", "rules-only"),
        claude_model=e("VERIDEL_CLAUDE_MODEL", "claude-opus-5-5"),
        ollama_url=e("OLLAMA_URL", "http://localhost:11434"),
        ollama_model=e("VERIDEL_OLLAMA_MODEL", "qwen2.5:3b-instruct"),
        hash_salt=e("VERIDEL_HASH_SALT", "dev-salt-change-me"),
        fernet_key=e("VERIDEL_FERNET_KEY", ""),
        smtp_host=e("SMTP_HOST", "localhost"),
        smtp_port=int(e("SMTP_PORT", "51025")),
        test_mode=e("VERIDEL_TEST_MODE", "0") == "1",
        llm_fields=e("VERIDEL_LLM_FIELDS", "auto"),
        llm_plan=e("VERIDEL_LLM_PLAN", "auto"),
    )
