"""Database-persisted authoring drafts and the shared publish path.

A draft document is the authors' editable truth: a mapping of source-pack file
names to their parsed YAML bodies, stored as JSON. Publishing captures the
document once, serializes it to the exact source bytes, and runs the shared
"capture once -> strict validation -> compile -> publish" core, so a file
import and a draft follow identical semantics and one validation path.

The editor never writes the server content-pack directory, and a published
SPV's manifest is never edited in place: continuing means publishing a new
immutable version.
"""

from __future__ import annotations

import io
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping

import yaml
from sqlalchemy import update
from sqlalchemy.orm import Session

from ..content.compiler import canonical_json
from ..content.loader_v2 import compute_source_hash
from ..models.content_v2 import ContentV2Error
from ..storage.models import ContentAuthoringDraftModel, StoryPackageVersionModel, generate_uuid

#: The draft document is a mapping of YAML file name -> parsed body.
MAX_DOCUMENT_BYTES = 1024 * 1024
MAX_DOCUMENT_DEPTH = 32
MAX_DOCUMENT_NODES = 20000

REQUIRED_DRAFT_FILES = ("pack.yaml", "world.yaml", "locations.yaml", "initial_state.yaml")


class ContentAuthoringError(Exception):
    """A fail-closed authoring draft error."""

    def __init__(self, code: str, message: str, *, path: str = "") -> None:
        self.code = code
        self.message = message
        self.path = path
        super().__init__(f"{code}{f' at {path}' if path else ''}: {message}")


@dataclass(frozen=True)
class DraftDiagnostics:
    is_valid: bool
    issues: tuple[dict[str, str], ...]
    package_id: str | None
    pack_version: str | None
    source_hash: str | None
    runtime_hash: str | None
    bundle_schema_version: int | None
    engine_rules_version: int | None
    counts: Mapping[str, int]

    def to_dict(self) -> dict[str, Any]:
        return {
            "is_valid": self.is_valid,
            "issues": [dict(issue) for issue in self.issues],
            "package_id": self.package_id,
            "pack_version": self.pack_version,
            "source_hash": self.source_hash,
            "runtime_hash": self.runtime_hash,
            "bundle_schema_version": self.bundle_schema_version,
            "engine_rules_version": self.engine_rules_version,
            "counts": dict(self.counts),
        }


def check_document_budget(document: Any) -> None:
    """Reject oversized or overly nested documents before any parse or write."""
    if not isinstance(document, Mapping):
        raise ContentAuthoringError("CONTENT_DRAFT_TYPE", "draft document must be an object")
    try:
        encoded = canonical_json(document)
    except (TypeError, ValueError) as exc:
        raise ContentAuthoringError("CONTENT_DRAFT_NOT_JSON", f"draft document is not JSON-serializable: {exc}") from exc
    if len(encoded.encode("utf-8")) > MAX_DOCUMENT_BYTES:
        raise ContentAuthoringError("CONTENT_DRAFT_TOO_LARGE", f"draft document exceeds {MAX_DOCUMENT_BYTES} bytes")
    nodes = 0

    def visit(value: Any, depth: int) -> None:
        nonlocal nodes
        nodes += 1
        if depth > MAX_DOCUMENT_DEPTH:
            raise ContentAuthoringError("CONTENT_DRAFT_TOO_DEEP", f"draft document nesting exceeds {MAX_DOCUMENT_DEPTH}")
        if nodes > MAX_DOCUMENT_NODES:
            raise ContentAuthoringError("CONTENT_DRAFT_TOO_LARGE", f"draft document exceeds {MAX_DOCUMENT_NODES} nodes")
        if isinstance(value, Mapping):
            for child in value.values():
                visit(child, depth + 1)
        elif isinstance(value, (list, tuple)):
            for child in value:
                visit(child, depth + 1)

    visit(document, 1)


def document_to_yaml_files(document: Mapping[str, Any]) -> dict[str, bytes]:
    """Serialize the draft document into the exact source-pack YAML bytes.

    Only top-level ``*.yaml`` file names are accepted; nested paths or absolute
    names are rejected so a draft can never escape the pack layout.
    """
    files: dict[str, bytes] = {}
    for name, body in document.items():
        if not isinstance(name, str) or not name.endswith(".yaml") or "/" in name or name != name.strip():
            raise ContentAuthoringError("CONTENT_DRAFT_FILE_NAME", f"invalid draft file name {name!r}")
        buffer = io.StringIO()
        yaml.safe_dump(body, buffer, allow_unicode=True, sort_keys=False, default_flow_style=False)
        files[name] = buffer.getvalue().encode("utf-8")
    for required in REQUIRED_DRAFT_FILES:
        if required not in files:
            raise ContentAuthoringError("CONTENT_DRAFT_INCOMPLETE", f"required draft file {required!r} is missing")
    return files


def _draft_to_dict(draft: ContentAuthoringDraftModel) -> dict[str, Any]:
    return {
        "id": draft.id,
        "title": draft.title,
        "document": draft.document_json,
        "revision": draft.revision,
        "author_id": draft.author_id,
        "source_version_id": draft.source_version_id,
        "last_published_version_id": draft.last_published_version_id,
        "created_at": draft.created_at.isoformat() if draft.created_at else None,
        "updated_at": draft.updated_at.isoformat() if draft.updated_at else None,
    }


def create_draft(
    db: Session,
    *,
    title: str,
    document: Mapping[str, Any],
    author_id: str | None = None,
    source_version_id: str | None = None,
) -> dict[str, Any]:
    """Create a draft. Syntax-invalid documents are rejected; semantically
    incomplete but well-formed documents are stored and surface as diagnostics
    from ``validate_draft``."""
    if not title or not isinstance(title, str) or len(title) > 200:
        raise ContentAuthoringError("CONTENT_DRAFT_TITLE", "draft title must be 1-200 characters")
    check_document_budget(document)
    # Force one JSON round-trip so stored values are canonical JSON values.
    document = json.loads(canonical_json(document))
    if source_version_id is not None and db.get(StoryPackageVersionModel, source_version_id) is None:
        raise ContentAuthoringError("CONTENT_DRAFT_SOURCE_MISSING", f"source version {source_version_id!r} does not exist")
    draft = ContentAuthoringDraftModel(
        id=generate_uuid(),
        title=title,
        document_json=document,
        revision=1,
        author_id=author_id,
        source_version_id=source_version_id,
        last_published_version_id=None,
    )
    db.add(draft)
    db.commit()
    db.refresh(draft)
    return _draft_to_dict(draft)


def get_draft(db: Session, draft_id: str) -> dict[str, Any] | None:
    draft = db.get(ContentAuthoringDraftModel, draft_id)
    return _draft_to_dict(draft) if draft is not None else None


def list_drafts(db: Session, *, limit: int = 50) -> list[dict[str, Any]]:
    rows = (
        db.query(ContentAuthoringDraftModel)
        .order_by(ContentAuthoringDraftModel.updated_at.desc())
        .limit(max(1, min(int(limit), 200)))
        .all()
    )
    return [_draft_to_dict(row) for row in rows]


def update_draft(
    db: Session,
    draft_id: str,
    *,
    document: Mapping[str, Any],
    expected_revision: int,
    title: str | None = None,
) -> dict[str, Any]:
    """Atomically update one draft revision or reject a stale writer.

    The revision predicate is part of the UPDATE itself, so concurrent writers
    cannot both pass a detached read/check and overwrite one another. Any SQL or
    commit failure rolls back this unit of work before it reaches the API layer.
    """
    check_document_budget(document)
    document = json.loads(canonical_json(document))
    if not isinstance(expected_revision, int) or isinstance(expected_revision, bool):
        raise ContentAuthoringError("CONTENT_DRAFT_REVISION", "expected_revision must be an integer")
    if title is not None and (not title or len(title) > 200):
        raise ContentAuthoringError("CONTENT_DRAFT_TITLE", "draft title must be 1-200 characters")

    values: dict[str, Any] = {
        "document_json": document,
        "revision": expected_revision + 1,
        "updated_at": datetime.now(),
    }
    if title is not None:
        values["title"] = title

    try:
        result = db.execute(
            update(ContentAuthoringDraftModel)
            .where(
                ContentAuthoringDraftModel.id == draft_id,
                ContentAuthoringDraftModel.revision == expected_revision,
            )
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            # End the failed conditional write before distinguishing a missing
            # draft from a stale revision. No state is changed on this path.
            db.rollback()
            current = db.get(ContentAuthoringDraftModel, draft_id)
            if current is None:
                raise ContentAuthoringError(
                    "CONTENT_DRAFT_MISSING",
                    f"draft {draft_id!r} does not exist",
                )
            raise ContentAuthoringError(
                "DRAFT_REVISION_CONFLICT",
                f"draft revision moved to {current.revision}; expected {expected_revision}",
            )
        db.commit()
    except Exception:
        db.rollback()
        raise

    draft = db.get(ContentAuthoringDraftModel, draft_id)
    if draft is None:
        # The successful UPDATE is authoritative; this guards unexpected
        # disappearance without turning a committed write into a retryable edit.
        raise ContentAuthoringError("CONTENT_DRAFT_MISSING", f"draft {draft_id!r} disappeared after update")
    db.refresh(draft)
    return _draft_to_dict(draft)


def validate_draft(document: Mapping[str, Any]) -> DraftDiagnostics:
    """Strict validation with zero business writes: parse -> validate -> compile."""
    from .content_publish_service import _compile, load_pack_files

    try:
        check_document_budget(document)
        files = document_to_yaml_files(document)
    except ContentAuthoringError as exc:
        return DraftDiagnostics(
            is_valid=False,
            issues=({"code": exc.code, "path": exc.path, "message": exc.message},),
            package_id=None,
            pack_version=None,
            source_hash=None,
            runtime_hash=None,
            bundle_schema_version=None,
            engine_rules_version=None,
            counts={},
        )
    source_hash = compute_source_hash(files)
    try:
        pack = load_pack_files(files)
        compiled = _compile(pack, source_hash)
    except ContentV2Error as error:
        return DraftDiagnostics(
            is_valid=False,
            issues=({"code": error.code, "path": error.path, "message": error.message},),
            package_id=None,
            pack_version=None,
            source_hash=source_hash,
            runtime_hash=None,
            bundle_schema_version=None,
            engine_rules_version=None,
            counts={},
        )
    except Exception as exc:  # loader/validator raise ContentV2Error subclasses
        return DraftDiagnostics(
            is_valid=False,
            issues=({"code": "CONTENT_VALIDATION_FAILED", "path": "", "message": str(exc)},),
            package_id=None,
            pack_version=None,
            source_hash=source_hash,
            runtime_hash=None,
            bundle_schema_version=None,
            engine_rules_version=None,
            counts={},
        )
    from .content_publish_service import _counts

    return DraftDiagnostics(
        is_valid=True,
        issues=(),
        package_id=pack.manifest.id,
        pack_version=pack.manifest.version,
        source_hash=source_hash,
        runtime_hash=compiled.runtime_hash,
        bundle_schema_version=compiled.bundle_schema_version,
        engine_rules_version=compiled.engine_rules_version,
        counts=_counts(pack),
    )


def publish_draft(
    db: Session,
    draft_id: str,
    *,
    expected_revision: int,
    version: str | None = None,
    story_package_id: str | None = None,
) -> dict[str, Any]:
    """Publish a draft as a new immutable version in one managed unit of work.

    The draft row is locked, its revision re-checked, the document captured once
    and handed to the shared publish core. Any failure rolls back the whole
    publish; an identical (package, version, content) republish is idempotent,
    and a same-version different-content publish is refused without overwrite.
    """
    from .content_publish_service import ContentPublishError, publish_pack_files

    draft = (
        db.query(ContentAuthoringDraftModel)
        .filter(ContentAuthoringDraftModel.id == draft_id)
        .with_for_update()
        .one_or_none()
    )
    if draft is None:
        raise ContentAuthoringError("CONTENT_DRAFT_MISSING", f"draft {draft_id!r} does not exist")
    if not isinstance(expected_revision, int) or isinstance(expected_revision, bool):
        raise ContentAuthoringError("CONTENT_DRAFT_REVISION", "expected_revision must be an integer")
    if draft.revision != expected_revision:
        raise ContentAuthoringError(
            "DRAFT_REVISION_CONFLICT",
            f"draft revision moved to {draft.revision}; expected {expected_revision}",
        )
    check_document_budget(draft.document_json or {})
    files = document_to_yaml_files(draft.document_json or {})
    try:
        result = publish_pack_files(
            db,
            files=files,
            story_package_id=story_package_id,
            version=version,
        )
    except ContentPublishError as error:
        if error.code == "CONTENT_VERSION_CONFLICT":
            raise ContentAuthoringError(
                "CONTENT_VERSION_CONFLICT",
                error.message,
                path=error.path,
            ) from error
        raise
    draft.last_published_version_id = result.version_id
    # A publish mutates the draft's publishing state; the revision advances so
    # a concurrent author's stale expected_revision can never race a publish.
    draft.revision = (draft.revision or 0) + 1
    draft.updated_at = datetime.now()
    db.commit()
    return {
        "draft_id": draft.id,
        "revision": draft.revision,
        "version_id": result.version_id,
        "world_id": result.world_id,
        "runtime_hash": result.runtime_hash,
        "source_hash": result.source_hash,
        "created": result.created,
    }


__all__ = [
    "ContentAuthoringError",
    "DraftDiagnostics",
    "MAX_DOCUMENT_BYTES",
    "check_document_budget",
    "document_to_yaml_files",
    "create_draft",
    "get_draft",
    "list_drafts",
    "update_draft",
    "validate_draft",
    "publish_draft",
]
