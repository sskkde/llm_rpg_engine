"""MVP authoring drafts: CRUD, revision CAS, zero-write validation, atomic publish.

Each test uses a private SQLite engine so service-level commits and rollbacks are
real transaction boundaries. Publishing goes through the shared "capture once ->
strict validation -> compile -> publish" core, matching file-import semantics.
"""

import copy

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from llm_rpg.storage.database import Base
import llm_rpg.storage.models  # noqa: F401 — register all mapped tables
from llm_rpg.core.content_authoring_service import (
    ContentAuthoringError,
    check_document_budget,
    create_draft,
    document_to_yaml_files,
    get_draft,
    list_drafts,
    publish_draft,
    update_draft,
    validate_draft,
)


@pytest.fixture()
def authoring_session():
    """Use a private committed SQLite DB; service rollback must not unwind an outer test transaction."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def draft_document():
    """A minimal but valid schema 3 document (two locations, one rule)."""
    return {
        "pack.yaml": {
            "schema_version": 3,
            "id": "draft_test_pack",
            "name": "草稿测试",
            "version": "0.1.0",
        },
        "world.yaml": {
            "world": {
                "id": "draft_test_world",
                "name": "草稿世界",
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
            "routes": [{"from": "gate", "to": "plaza", "travel_ticks": 2, "bidirectional": True}],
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
        "lore.yaml": {"lore": [{"id": "hint", "name": "线索", "text": "广场的石碑微微发亮。", "tags": []}]},
        "interactions.yaml": {
            "interactions": [
                {"id": "stele", "location_id": "plaza", "name": "石碑", "description": "",
                 "action": "observe", "duration_minutes": 1, "reveals": ["hint"]}
            ]
        },
        "beliefs.yaml": {"initial_beliefs": []},
        "outcomes.yaml": {"outcomes": [{"id": "win", "status": "succeeded", "reason_code": "won", "description": ""}]},
    }


def test_draft_crud_and_revision_cas(authoring_session, draft_document):
    created = create_draft(authoring_session, title="第一稿", document=draft_document)
    assert created["revision"] == 1
    assert created["title"] == "第一稿"

    fetched = get_draft(authoring_session, created["id"])
    assert fetched["document"] == draft_document

    updated = update_draft(authoring_session, created["id"], document=draft_document, expected_revision=1, title="第二稿")
    assert updated["revision"] == 2
    assert updated["title"] == "第二稿"

    # A stale revision never overwrites the newer edit.
    with pytest.raises(ContentAuthoringError) as excinfo:
        update_draft(authoring_session, created["id"], document=draft_document, expected_revision=1)
    assert excinfo.value.code == "DRAFT_REVISION_CONFLICT"
    assert get_draft(authoring_session, created["id"])["revision"] == 2

    assert len(list_drafts(authoring_session)) == 1
    with pytest.raises(ContentAuthoringError):
        create_draft(authoring_session, title="", document=draft_document)


def test_validate_draft_is_read_only_and_reports_diagnostics(authoring_session, draft_document):
    created = create_draft(authoring_session, title="校验稿", document=draft_document)
    diagnostics = validate_draft(created["document"])
    assert diagnostics.is_valid is True
    assert diagnostics.package_id == "draft_test_pack"
    assert diagnostics.bundle_schema_version == 2
    assert diagnostics.engine_rules_version == 2
    assert diagnostics.runtime_hash
    # Validation writes nothing: the draft is unchanged.
    assert get_draft(authoring_session, created["id"])["revision"] == 1

    broken = copy.deepcopy(created["document"])
    broken["locations.yaml"]["locations"][1]["id"] = "gate"
    broken["rules.yaml"]["rules"][0]["effects"] = [
        {"type": "knowledge_reveal", "lore": "missing_lore", "subject": "player"}
    ]
    bad = validate_draft(broken)
    assert bad.is_valid is False
    assert bad.issues

    incomplete = copy.deepcopy(draft_document)
    del incomplete["world.yaml"]
    report = validate_draft(incomplete)
    assert report.is_valid is False


def test_document_budget_and_file_name_guards(draft_document):
    check_document_budget(draft_document)  # valid
    with pytest.raises(ContentAuthoringError):
        check_document_budget(["not", "an", "object"])
    with pytest.raises(ContentAuthoringError):
        document_to_yaml_files({"../escape.yaml": {}})
    with pytest.raises(ContentAuthoringError):
        document_to_yaml_files({"nested/dir.yaml": {}})
    incomplete = {k: v for k, v in draft_document.items() if k != "world.yaml"}
    with pytest.raises(ContentAuthoringError):
        document_to_yaml_files(incomplete)


def test_publish_draft_atomic_idempotent_and_conflict(authoring_session, draft_document):
    created = create_draft(authoring_session, title="发布稿", document=draft_document)
    result = publish_draft(authoring_session, created["id"], expected_revision=1)
    assert result["created"] is True
    assert result["version_id"]
    assert result["world_id"]
    assert result["runtime_hash"]

    # The draft records the publish link and bumps its revision.
    updated = get_draft(authoring_session, created["id"])
    assert updated["last_published_version_id"] == result["version_id"]
    assert updated["revision"] == 2

    # Republishing the same content idempotently returns the same version.
    again = publish_draft(authoring_session, created["id"], expected_revision=2)
    assert again["created"] is False
    assert again["version_id"] == result["version_id"]

    # A content change under the same version is refused without overwrite.
    changed = copy.deepcopy(draft_document)
    changed["world.yaml"]["world"]["description"] = "改动后的世界"
    update_draft(authoring_session, created["id"], document=changed, expected_revision=3)
    with pytest.raises(ContentAuthoringError) as excinfo:
        publish_draft(authoring_session, created["id"], expected_revision=4)
    assert excinfo.value.code == "CONTENT_VERSION_CONFLICT"

    # Publishing a different version from the same draft works.
    result2 = publish_draft(authoring_session, created["id"], expected_revision=4, version="0.2.0")
    assert result2["created"] is True
    assert result2["version_id"] != result["version_id"]

    # A stale revision never publishes.
    with pytest.raises(ContentAuthoringError) as excinfo:
        publish_draft(authoring_session, created["id"], expected_revision=1)
    assert excinfo.value.code == "DRAFT_REVISION_CONFLICT"


def test_update_draft_rolls_back_when_commit_fails(authoring_session, draft_document, monkeypatch):
    created = create_draft(authoring_session, title="回滚稿", document=draft_document)
    changed = copy.deepcopy(draft_document)
    changed["world.yaml"]["world"]["description"] = "不得持久化"

    def fail_commit():
        raise RuntimeError("simulated commit failure")

    with monkeypatch.context() as patcher:
        patcher.setattr(authoring_session, "commit", fail_commit)
        with pytest.raises(RuntimeError, match="simulated commit failure"):
            update_draft(authoring_session, created["id"], document=changed, expected_revision=1)

    authoring_session.expire_all()
    unchanged = get_draft(authoring_session, created["id"])
    assert unchanged["revision"] == 1
    assert unchanged["document"] == draft_document
