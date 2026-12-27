"""
Integration tests for timezone-aware save slot timestamps (Issue #8).
"""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from llm_rpg.main import app
from llm_rpg.storage.database import Base, get_db
from llm_rpg.storage.repositories import (
    SaveSlotRepository,
    SessionRepository,
    WorldRepository,
)


TEST_DATABASE_URL = "sqlite:///:memory:"


def parse_timestamp(raw):
    assert isinstance(raw, str)
    assert raw.endswith("Z") or raw.endswith("+00:00"), raw
    parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    assert parsed.tzinfo is not None
    assert parsed.utcoffset() == timedelta(0)
    return parsed.astimezone(timezone.utc)


def expected_utc_from_naive(value: datetime) -> datetime:
    return value.astimezone().astimezone(timezone.utc)


@pytest.fixture(scope="function")
def tz_db_engine():
    engine = create_engine(
        TEST_DATABASE_URL,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    yield engine
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


@pytest.fixture(scope="function")
def tz_db_session(tz_db_engine):
    SessionLocal = sessionmaker(bind=tz_db_engine)
    session = SessionLocal()
    yield session
    session.close()


@pytest.fixture(scope="function")
def tz_client(tz_db_engine):
    def override_get_db():
        SessionLocal = sessionmaker(bind=tz_db_engine)
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture(scope="function")
def tz_auth_headers(tz_client):
    response = tz_client.post(
        "/auth/register",
        json={
            "username": f"tzuser_{uuid.uuid4().hex[:8]}",
            "email": f"tz_{uuid.uuid4().hex[:8]}@example.com",
            "password": "SecurePass123!",
        },
    )
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_save_slot_timestamps_are_utc_aware_across_endpoints(tz_client, tz_auth_headers):
    before_create = datetime.now(timezone.utc)
    create_response = tz_client.post(
        "/saves",
        json={"slot_number": 1, "name": "Timezone Save"},
        headers=tz_auth_headers,
    )
    after_create = datetime.now(timezone.utc)
    assert create_response.status_code == 201, create_response.text

    created_at = parse_timestamp(create_response.json()["created_at"])
    tolerance = timedelta(seconds=1)
    assert before_create - tolerance <= created_at <= after_create + tolerance

    slot_id = create_response.json()["id"]

    list_response = tz_client.get("/saves", headers=tz_auth_headers)
    assert list_response.status_code == 200
    listed = list_response.json()
    assert len(listed) == 1
    assert parse_timestamp(listed[0]["created_at"]) == created_at

    update_response = tz_client.put(
        f"/saves/{slot_id}",
        json={"name": "Renamed Save"},
        headers=tz_auth_headers,
    )
    assert update_response.status_code == 200
    assert parse_timestamp(update_response.json()["created_at"]) == created_at

    detail_response = tz_client.get(f"/saves/{slot_id}", headers=tz_auth_headers)
    assert detail_response.status_code == 200
    detail = detail_response.json()
    assert parse_timestamp(detail["created_at"]) == created_at
    assert detail["sessions"] == []


def test_detail_normalizes_legacy_naive_timestamps(
    tz_client, tz_db_session, tz_auth_headers
):
    create_response = tz_client.post(
        "/saves",
        json={"slot_number": 1, "name": "Legacy Save"},
        headers=tz_auth_headers,
    )
    assert create_response.status_code == 201, create_response.text
    slot_id = create_response.json()["id"]

    me_response = tz_client.get("/auth/me", headers=tz_auth_headers)
    assert me_response.status_code == 200
    user_id = me_response.json()["id"]

    legacy_slot_time = datetime(2024, 1, 2, 3, 4, 5)
    legacy_started_at = datetime(2024, 1, 2, 4, 5, 6)
    legacy_last_played_at = datetime(2024, 1, 2, 5, 6, 7)

    SaveSlotRepository(tz_db_session).update(
        slot_id, {"created_at": legacy_slot_time}
    )
    world = WorldRepository(tz_db_session).create(
        {
            "code": f"tz_world_{uuid.uuid4().hex[:8]}",
            "name": "Timezone World",
            "genre": "xianxia",
            "lore_summary": "A test world for legacy timestamp tests",
            "status": "active",
        }
    )
    SessionRepository(tz_db_session).create(
        {
            "user_id": user_id,
            "save_slot_id": slot_id,
            "world_id": world.id,
            "status": "active",
            "started_at": legacy_started_at,
            "last_played_at": legacy_last_played_at,
        }
    )

    detail_response = tz_client.get(f"/saves/{slot_id}", headers=tz_auth_headers)
    assert detail_response.status_code == 200
    detail = detail_response.json()

    assert parse_timestamp(detail["created_at"]) == expected_utc_from_naive(
        legacy_slot_time
    )
    assert len(detail["sessions"]) == 1
    session = detail["sessions"][0]
    assert parse_timestamp(session["started_at"]) == expected_utc_from_naive(
        legacy_started_at
    )
    assert parse_timestamp(session["last_played_at"]) == expected_utc_from_naive(
        legacy_last_played_at
    )
