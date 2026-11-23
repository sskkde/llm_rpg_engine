"""Canonical compilation of strict content pack models into RuntimeBundle."""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from typing import Any, Union

from llm_rpg.models.content_v2 import (
    BUNDLE_SCHEMA_VERSION,
    BUNDLE_SCHEMA_VERSION_V2,
    BUNDLE_SCHEMA_VERSION_V3,
    ENGINE_RULES_VERSION,
    ENGINE_RULES_VERSION_V2,
    ENGINE_RULES_VERSION_V3,
    ContentPackV2,
    ContentPackV3,
    ContentPackV4,
    ContentV2Error,
)
from llm_rpg.content.validator_v2 import validate_pack_v2, validate_pack_v3, validate_pack_v4


@dataclass(frozen=True)
class CompiledBundle:
    runtime_bundle: dict
    runtime_hash: str
    bundle_schema_version: int
    engine_rules_version: int
    ref_map: dict[str, str]


PackVersioned = Union[ContentPackV2, ContentPackV3, ContentPackV4]

# The frozen per-schema-version (bundle, rules) pairs. Schema 2 source packages
# always compile to bundle 1 / rules 1; schema 3 source packages to bundle 2 /
# rules 2; schema 4 source packages to bundle 3 / rules 3. Nothing else is
# accepted, and no mapping may change.
_SCHEMA_VERSION_PAIRS: dict[int, tuple[int, int]] = {
    2: (BUNDLE_SCHEMA_VERSION, ENGINE_RULES_VERSION),
    3: (BUNDLE_SCHEMA_VERSION_V2, ENGINE_RULES_VERSION_V2),
    4: (BUNDLE_SCHEMA_VERSION_V3, ENGINE_RULES_VERSION_V3),
}


def canonical_json(value: Any) -> str:
    """Serialize JSON data with deterministic key order and no whitespace."""
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def _runtime_hash_input(runtime_bundle: dict) -> dict:
    # _source is provenance only. It is kept beside the runtime configuration
    # in the returned artifact but deliberately excluded from semantic hashing.
    return {key: value for key, value in runtime_bundle.items() if key != "_source"}


def compute_runtime_hash(
    runtime_bundle: dict,
    *,
    bundle_schema_version: int = BUNDLE_SCHEMA_VERSION,
    engine_rules_version: int = ENGINE_RULES_VERSION,
) -> str:
    payload = {
        "bundle": _runtime_hash_input(runtime_bundle),
        "bundle_schema_version": bundle_schema_version,
        "engine_rules_version": engine_rules_version,
    }
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def _canonicalize_values(value: Any) -> Any:
    if isinstance(value, dict):
        normalized: dict[str, Any] = {}
        for key in sorted(value):
            child = value[key]
            if key == "tags" and isinstance(child, list):
                normalized[key] = sorted(set(child))
            else:
                normalized[key] = _canonicalize_values(child)
        return normalized
    if isinstance(value, list):
        return [_canonicalize_values(child) for child in value]
    return value


def _sort_by_id(values: list[dict]) -> list[dict]:
    return sorted(values, key=lambda item: item["id"])


def _canonical_routes(routes: list[dict]) -> list[dict]:
    directed: list[dict] = []
    for route in routes:
        current = dict(route)
        bidirectional = current.get("bidirectional", False)
        current["bidirectional"] = False
        directed.append(current)
        if bidirectional and current["from"] != current["to"]:
            reverse = dict(current)
            reverse["from"], reverse["to"] = current["to"], current["from"]
            directed.append(reverse)
    return sorted(directed, key=lambda route: (route["from"], route["to"]))


def _sorted_initial_state(initial_state: dict) -> dict:
    result = dict(initial_state)
    result["characters"] = sorted(result.get("characters", []), key=lambda item: item["id"])
    result["items"] = sorted(result.get("items", []), key=lambda item: item["id"])
    result["routes"] = sorted(result.get("routes", []), key=lambda item: (item["from"], item["to"]))
    result["schedules"] = sorted(
        result.get("schedules", []),
        key=lambda item: (item["character_id"], item.get("start_tick", 0), item["activity"], item["location_id"]),
    )
    return result


def _sort_nested_faction_collections(factions: list[dict]) -> list[dict]:
    result = []
    for faction in factions:
        current = dict(faction)
        current["goals"] = sorted(current.get("goals", []), key=lambda goal: goal["goal_id"])
        current["relationships"] = sorted(
            current.get("relationships", []),
            key=lambda relationship: relationship["target_faction_id"],
        )
        result.append(current)
    return result


def _ref_map(pack: PackVersioned) -> dict[str, str]:
    package_id = pack.manifest.id
    object_ids = [pack.world.id]
    for section in (
        pack.locations,
        pack.characters,
        pack.items,
        pack.rules,
        pack.schedules,
        pack.goals,
        pack.recipes,
        pack.knowledge_rules,
        pack.quests,
        pack.plot_beats,
        pack.factions,
        getattr(pack, "lore", ()),
        getattr(pack, "interactions", ()),
        getattr(pack, "outcomes", ()),
        getattr(pack, "abilities", ()),
        getattr(pack, "events", ()),
    ):
        object_ids.extend(item.id for item in section)
    refs: dict[str, str] = {}
    for object_id in sorted(object_ids):
        stable_ref = f"{package_id}/{object_id}"
        scoped = f"{package_id}:{pack.manifest.version}:{stable_ref}"
        refs[stable_ref] = str(uuid.uuid5(uuid.NAMESPACE_URL, f"content_v1:{scoped}"))
    return refs


_BUNDLE_SECTIONS = (
    "world",
    "locations",
    "routes",
    "characters",
    "items",
    "initial_state",
    "rules",
    "schedules",
    "goals",
    "recipes",
    "knowledge_rules",
    "quests",
    "plot_beats",
    "factions",
)

_V3_BUNDLE_SECTIONS = _BUNDLE_SECTIONS + (
    "lore",
    "interactions",
    "initial_beliefs",
    "outcomes",
    "abilities",
    "events",
)


def _canonical_bundle(pack: PackVersioned, sections: tuple[str, ...]) -> dict[str, Any]:
    dumped = pack.model_dump(mode="json", by_alias=True)
    runtime_bundle: dict[str, Any] = {}
    for section in sections:
        value = dumped.get(section, [])
        if section == "routes":
            runtime_bundle[section] = _canonical_routes(value)
        elif section == "initial_state":
            runtime_bundle[section] = _sorted_initial_state(value)
        elif section == "factions":
            runtime_bundle[section] = _sort_nested_faction_collections(_sort_by_id(value))
        elif section == "world":
            runtime_bundle[section] = value
        elif section == "initial_beliefs":
            # Belief entries have no stable id; sort by their declared key.
            runtime_bundle[section] = sorted(
                value, key=lambda item: (item.get("npc_id", ""), item.get("claim_ref", ""))
            )
        else:
            runtime_bundle[section] = _sort_by_id(value)
    return runtime_bundle


def _validate_and_compile(
    pack: PackVersioned, *, source_hash: str
) -> tuple[dict[str, Any], int, int, str]:
    """Validate one pack and return (bundle, bundle_version, rules_version, hash)."""
    schema_version = pack.manifest.schema_version
    if schema_version not in _SCHEMA_VERSION_PAIRS:  # pragma: no cover - schema literal guards this
        raise ContentV2Error(
            "CONTENT_PACK_SCHEMA_UNSUPPORTED",
            "manifest.schema_version",
            f"unsupported content pack schema version {schema_version!r}",
        )
    bundle_schema_version, engine_rules_version = _SCHEMA_VERSION_PAIRS[schema_version]
    if schema_version == 2:
        issues = validate_pack_v2(pack)  # type: ignore[arg-type]
    elif schema_version == 4:
        issues = validate_pack_v4(pack)  # type: ignore[arg-type]
    else:
        issues = validate_pack_v3(pack)  # type: ignore[arg-type]
    if issues:
        raise issues[0]
    sections = _BUNDLE_SECTIONS if schema_version == 2 else _V3_BUNDLE_SECTIONS
    runtime_bundle = _canonical_bundle(pack, sections)
    runtime_bundle["_source"] = {"source_hash": source_hash}
    runtime_bundle = _canonicalize_values(runtime_bundle)
    runtime_hash = compute_runtime_hash(
        runtime_bundle,
        bundle_schema_version=bundle_schema_version,
        engine_rules_version=engine_rules_version,
    )
    return runtime_bundle, bundle_schema_version, engine_rules_version, runtime_hash


def compile_pack_v2(pack: ContentPackV2, *, source_hash: str = "") -> CompiledBundle:
    """Compile a valid schema 2 pack to its deterministic, JSON-serialisable bundle."""
    runtime_bundle, bundle_schema_version, engine_rules_version, runtime_hash = _validate_and_compile(
        pack, source_hash=source_hash
    )
    return CompiledBundle(
        runtime_bundle=runtime_bundle,
        runtime_hash=runtime_hash,
        bundle_schema_version=bundle_schema_version,
        engine_rules_version=engine_rules_version,
        ref_map=_ref_map(pack),
    )


def compile_pack_v3(pack: ContentPackV3, *, source_hash: str = "") -> CompiledBundle:
    """Compile a valid schema 3 pack to bundle 2 / engine rules 2."""
    runtime_bundle, bundle_schema_version, engine_rules_version, runtime_hash = _validate_and_compile(
        pack, source_hash=source_hash
    )
    return CompiledBundle(
        runtime_bundle=runtime_bundle,
        runtime_hash=runtime_hash,
        bundle_schema_version=bundle_schema_version,
        engine_rules_version=engine_rules_version,
        ref_map=_ref_map(pack),
    )


def compile_pack_v4(pack: ContentPackV4, *, source_hash: str = "") -> CompiledBundle:
    """Compile a valid schema 4 pack to bundle 3 / engine rules 3."""
    runtime_bundle, bundle_schema_version, engine_rules_version, runtime_hash = _validate_and_compile(
        pack, source_hash=source_hash
    )
    return CompiledBundle(
        runtime_bundle=runtime_bundle,
        runtime_hash=runtime_hash,
        bundle_schema_version=bundle_schema_version,
        engine_rules_version=engine_rules_version,
        ref_map=_ref_map(pack),
    )


def compile_pack(pack: PackVersioned, *, source_hash: str = "") -> CompiledBundle:
    """Dispatch compilation on the pack's frozen schema version."""
    if isinstance(pack, ContentPackV4):
        return compile_pack_v4(pack, source_hash=source_hash)
    if isinstance(pack, ContentPackV3):
        return compile_pack_v3(pack, source_hash=source_hash)
    return compile_pack_v2(pack, source_hash=source_hash)
