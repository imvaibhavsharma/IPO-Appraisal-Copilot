"""
Alembic environment: migrates app.models' metadata on SQLite (local, tests) or PostgreSQL (Docker, AWS).

Inputs:   sqlalchemy.url from alembic.ini (tests set it) or settings.database_url
Outputs:  schema migrations
Tests:    tests/test_migrations.py (upgrade head matches the models; downgrade base removes every table)
Design:   docs/design.md §5, §14.1 (local database)
Status:   done (see docs/file-ownership.md)
"""

from logging.config import fileConfig

from alembic import context

import app.models  # noqa: F401  (registers every model on Base.metadata)
from app.config import settings
from app.core.db import make_engine
from app.models.base import Base

config = context.config
if config.config_file_name and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _url() -> str:
    return config.get_main_option("sqlalchemy.url") or settings.database_url


def _options(url: str) -> dict:
    return {
        "target_metadata": target_metadata,
        "compare_type": True,
        "render_as_batch": url.startswith("sqlite"),   # SQLite cannot ALTER most columns in place
    }


def run_migrations_offline() -> None:
    url = _url()
    context.configure(url=url, literal_binds=True, dialect_opts={"paramstyle": "named"}, **_options(url))
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    url = _url()
    engine = make_engine(url)
    with engine.connect() as connection:
        context.configure(connection=connection, **_options(url))
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
