"""LangGraph checkpoints in PostgreSQL, deserialized strictly (P07, ADR 0014).

Pinned: langgraph 1.3.5, langgraph-checkpoint 4.4.1, langgraph-checkpoint-postgres 3.3.0
(``uv.lock``). The tables come from migration 0009, never from ``setup()`` at runtime.

``JsonPlusSerializer`` defaults to *permissive* msgpack. Its own docstring warns that any
Python callable stored in checkpoint data is imported and run on load. Here it is strict:
``allowed_msgpack_modules=None`` admits only LangGraph's safe built-in types,
``allowed_json_modules=None`` admits no constructor, and ``pickle_fallback=False``. FilmState
holds strings and integers only, so nothing else is ever needed.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

PINNED_CHECKPOINT_MIGRATIONS = 10  # versions created by migration 0009


def strict_serializer() -> JsonPlusSerializer:
    return JsonPlusSerializer(
        pickle_fallback=False, allowed_json_modules=None, allowed_msgpack_modules=None
    )


@asynccontextmanager
async def open_checkpointer(conninfo: str) -> AsyncIterator[AsyncPostgresSaver]:
    """One saver per task run. ``conninfo`` is the runtime role's libpq URL (no SQLAlchemy
    driver prefix). The saver's connection is autocommit, with prepared statements off."""
    async with AsyncPostgresSaver.from_conn_string(conninfo, serde=strict_serializer()) as saver:
        yield saver
