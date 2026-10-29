"""Admin API integration for the database-backed MVP authoring loop.

This test exercises the HTTP contract using the shared SQLite test client; the
PostgreSQL concurrency guarantee is covered in test_mvp_authoring_postgres.py.
"""

import uuid

from passlib.context import CryptContext
from sqlalchemy.orm import sessionmaker

from llm_rpg.storage.repositories import UserRepository


_PASSWORD = "TestPass123!"


def _auth_headers(client, engine, *, is_admin: bool):
    suffix = uuid.uuid4().hex[:10]
    user_data = {
        "username": f"mvp_author_{suffix}",
        "email": f"mvp_author_{suffix}@test.invalid",
        "password": _PASSWORD,
    }
    session = sessionmaker(bind=engine)()
    try:
        user = UserRepository(session).create(
            {
                "username": user_data["username"],
                "email": user_data["email"],
                "password_hash": CryptContext(schemes=["bcrypt"], deprecated="auto").hash(_PASSWORD),
                "is_admin": is_admin,
            }
        )
        session.commit()
        user_id = str(user.id)
    finally:
        session.close()

    response = client.post(
        "/auth/login",
        json={"username": user_data["username"], "password": _PASSWORD},
    )
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}, user_id


def _valid_document(suffix: str):
    return {
        "pack.yaml": {
            "schema_version": 3,
            "id": f"mvp_api_{suffix}",
            "name": "网页作者API测试",
            "version": "0.1.0",
        },
        "world.yaml": {
            "world": {
                "id": f"mvp_api_world_{suffix}",
                "name": "API草稿世界",
                "description": "",
                "start_hour": 8,
                "start_tick": 0,
            }
        },
        "locations.yaml": {
            "locations": [
                {"id": "gate", "name": "山门", "description": ""},
                {"id": "plaza", "name": "广场", "description": ""},
            ],
            "routes": [
                {"from": "gate", "to": "plaza", "travel_ticks": 2, "bidirectional": True}
            ],
        },
        "initial_state.yaml": {
            "initial_state": {
                "player": {"location_id": "gate", "alive": True},
                "flags": {"opened": False},
            }
        },
        "rules.yaml": {
            "rules": [
                {
                    "id": "open_route",
                    "trigger": {"type": "on_time_crossed", "due_tick": 3, "phase": "environment"},
                    "effects": [{"type": "flag_set", "key": "opened", "value": True}],
                    "fire_policy": {"mode": "once_per_instance"},
                }
            ]
        },
        "lore.yaml": {"lore": [{"id": "hint", "name": "线索", "text": "石碑微微发亮。", "tags": []}]},
        "interactions.yaml": {
            "interactions": [
                {
                    "id": "stele",
                    "location_id": "plaza",
                    "name": "石碑",
                    "description": "",
                    "action": "observe",
                    "duration_minutes": 1,
                    "reveals": ["hint"],
                }
            ]
        },
        "beliefs.yaml": {"initial_beliefs": []},
        "outcomes.yaml": {
            "outcomes": [{"id": "win", "status": "succeeded", "reason_code": "won", "description": ""}]
        },
    }


def test_admin_draft_api_create_save_validate_publish_and_auth(client, engine):
    admin_headers, admin_id = _auth_headers(client, engine, is_admin=True)
    player_headers, _ = _auth_headers(client, engine, is_admin=False)
    document = _valid_document(uuid.uuid4().hex[:8])

    created_response = client.post(
        "/admin/content-drafts",
        headers=admin_headers,
        json={"title": "青云试玩草稿", "document": document},
    )
    assert created_response.status_code == 201
    created = created_response.json()
    draft_id = created["id"]
    assert created["revision"] == 1
    assert created["author_id"] == admin_id

    assert client.get(f"/admin/content-drafts/{draft_id}", headers=admin_headers).json()["document"] == document
    assert any(row["id"] == draft_id for row in client.get("/admin/content-drafts", headers=admin_headers).json())

    edited_document = {**document, "world.yaml": {"world": {**document["world.yaml"]["world"], "description": "初稿修订"}}}
    saved = client.put(
        f"/admin/content-drafts/{draft_id}",
        headers=admin_headers,
        json={"document": edited_document, "expected_revision": 1, "title": "已保存草稿"},
    )
    assert saved.status_code == 200
    assert saved.json()["revision"] == 2
    assert saved.json()["document"] == edited_document

    stale = client.put(
        f"/admin/content-drafts/{draft_id}",
        headers=admin_headers,
        json={"document": document, "expected_revision": 1},
    )
    assert stale.status_code == 409
    assert client.get(f"/admin/content-drafts/{draft_id}", headers=admin_headers).json()["document"] == edited_document

    diagnostics = client.post(f"/admin/content-drafts/{draft_id}/validate", headers=admin_headers)
    assert diagnostics.status_code == 200
    assert diagnostics.json()["is_valid"] is True

    published = client.post(
        f"/admin/content-drafts/{draft_id}/publish",
        headers=admin_headers,
        json={"expected_revision": 2},
    )
    assert published.status_code == 200
    result = published.json()
    assert result["version_id"]
    assert result["world_id"]
    assert client.get(f"/admin/content-drafts/{draft_id}", headers=admin_headers).json()["revision"] == 3

    assert client.post(
        "/admin/content-drafts",
        headers=player_headers,
        json={"title": "玩家不得创建", "document": document},
    ).status_code == 403
    assert client.get(f"/admin/content-drafts/{draft_id}").status_code == 401
