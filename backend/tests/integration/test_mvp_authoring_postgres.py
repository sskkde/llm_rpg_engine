"""PostgreSQL concurrency gate for atomic authoring draft revision CAS.

The test creates a disposable database derived only from PHASE1_TEST_DATABASE_URL;
it is intentionally not run in the local workspace.
"""

import os
import re
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from llm_rpg.core.content_authoring_service import ContentAuthoringError, create_draft, get_draft, update_draft


@pytest.fixture
def pg_engine(monkeypatch):
    required = os.getenv("PHASE1_REQUIRE_POSTGRES") == "1"
    raw_url = os.getenv("PHASE1_TEST_DATABASE_URL")
    if required and not raw_url:
        pytest.fail("PHASE1_REQUIRE_POSTGRES=1 requires PHASE1_TEST_DATABASE_URL")
    if not raw_url:
        pytest.skip("MVP authoring concurrency requires PHASE1_TEST_DATABASE_URL")

    base_url = make_url(raw_url)
    if base_url.get_backend_name() != "postgresql":
        pytest.fail("PHASE1_TEST_DATABASE_URL must use PostgreSQL")
    if base_url.drivername != "postgresql+psycopg2":
        pytest.fail("PHASE1_TEST_DATABASE_URL must explicitly use psycopg2")

    database_name = f"mvp_authoring_{uuid.uuid4().hex}"
    admin_engine = create_engine(base_url)
    engine = None
    database_created = False
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    try:
        with admin_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.execute(text(f'CREATE DATABASE "{database_name}"'))
        database_created = True

        database_url = base_url.set(database=database_name)
        rendered_url = database_url.render_as_string(hide_password=False)
        monkeypatch.setenv("DATABASE_URL", rendered_url)
        config.set_main_option("sqlalchemy.url", rendered_url.replace("%", "%%"))
        engine = create_engine(database_url)
        command.upgrade(config, "head")
        yield engine
    finally:
        if engine is not None:
            engine.dispose()
        if database_created:
            with admin_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
                connection.execute(
                    text(f'DROP DATABASE IF EXISTS "{database_name}" WITH (FORCE)')
                )
        admin_engine.dispose()


def test_two_concurrent_updates_with_same_revision_have_one_winner(pg_engine):
    suffix = uuid.uuid4().hex[:10]
    initial_document = {"pack.yaml": {"id": f"mvp_pg_{suffix}"}}
    session_factory = sessionmaker(bind=pg_engine, expire_on_commit=False)
    with session_factory() as session:
        draft = create_draft(session, title="并发草稿", document=initial_document)
        draft_id = draft["id"]

    write_barrier = threading.Barrier(2)

    def synchronize_update(connection, cursor, statement, parameters, context, executemany):
        normalized = re.sub(r'["`]', "", statement).lstrip().lower()
        if normalized.startswith("update content_authoring_drafts "):
            # Both workers reach the write statement before either can commit.
            write_barrier.wait(timeout=20)

    event.listen(pg_engine, "before_cursor_execute", synchronize_update)

    def attempt(description: str):
        document = {"pack.yaml": {"id": f"mvp_pg_{suffix}", "description": description}}
        with session_factory() as session:
            try:
                result = update_draft(
                    session,
                    draft_id,
                    document=document,
                    expected_revision=1,
                )
                return "saved", result["revision"]
            except ContentAuthoringError as error:
                return "conflict", error.code

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(attempt, "writer-a"), executor.submit(attempt, "writer-b")]
            outcomes = [future.result(timeout=30) for future in futures]
    finally:
        event.remove(pg_engine, "before_cursor_execute", synchronize_update)

    assert [kind for kind, _ in outcomes].count("saved") == 1
    assert [kind for kind, _ in outcomes].count("conflict") == 1
    conflict = next(value for kind, value in outcomes if kind == "conflict")
    assert conflict == "DRAFT_REVISION_CONFLICT"

    with session_factory() as session:
        persisted = get_draft(session, draft_id)
    assert persisted["revision"] == 2
    assert persisted["document"]["pack.yaml"]["description"] in {"writer-a", "writer-b"}
