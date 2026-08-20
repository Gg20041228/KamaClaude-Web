from __future__ import annotations

import pytest

from kama_claude.core.persistence.engine import create_engine
from kama_claude.core.persistence.models import Base


def test_persistence_metadata_contains_expected_tables() -> None:
    assert set(Base.metadata.tables) == {"sessions", "runs", "messages"}


def test_message_sequence_is_unique_per_session() -> None:
    constraints = Base.metadata.tables["messages"].constraints
    names = {constraint.name for constraint in constraints}
    assert "uq_messages_session_sequence" in names


def test_create_engine_rejects_empty_url() -> None:
    with pytest.raises(ValueError, match="must not be empty"):
        create_engine("")


def test_create_engine_rejects_non_postgres_url() -> None:
    with pytest.raises(ValueError, match="PostgreSQL"):
        create_engine("sqlite+aiosqlite:///:memory:")


def test_create_engine_accepts_managed_postgres_url() -> None:
    engine = create_engine("postgresql://kama:secret@db.internal/kamacloud")

    assert engine.url.drivername == "postgresql+asyncpg"
