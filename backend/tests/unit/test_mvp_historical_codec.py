"""Golden v1 artifacts were independently generated from commit 249b0c3 remotely.

Unlike reconstructing a digest from today's compiler, these fixtures pin the
historical schema-2 source hash, full v1 JSON codec, semantic digest and ref map.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from llm_rpg.content.compiler import canonical_json, compile_pack_v2
from llm_rpg.content.loader_v2 import capture_pack_bytes, compute_source_hash, load_pack_v2
from llm_rpg.content.runtime_models import build_compiled_rules


ROOT = Path(__file__).resolve().parents[3]
GOLDEN = Path(__file__).resolve().parents[1] / "fixtures/legacy_bundle1_249b0c3.json"
REFERENCE_COMMIT = "249b0c3ce4fdfb9d7c98fd0a4d50a406da25aa97"


@pytest.mark.parametrize("package_id", ["trial_micro_config", "misty_ford"])
def test_schema2_compilation_and_decoder_match_historical_v1_artifact(package_id):
    fixtures = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert fixtures["reference_commit"] == REFERENCE_COMMIT
    expected = fixtures["artifacts"][package_id]
    directory = ROOT / "content_packs" / package_id
    source_hash = compute_source_hash(capture_pack_bytes(directory))
    compiled = compile_pack_v2(load_pack_v2(directory), source_hash=source_hash)
    assert source_hash == expected["source_hash"]
    assert compiled.runtime_hash == expected["runtime_hash"]
    assert compiled.bundle_schema_version == expected["bundle_schema_version"] == 1
    assert compiled.engine_rules_version == expected["engine_rules_version"] == 1
    assert compiled.runtime_bundle == expected["runtime_bundle"]
    assert compiled.ref_map == expected["ref_map"]
    encoded = canonical_json(compiled.runtime_bundle).encode("utf-8")
    assert hashlib.sha256(encoded).hexdigest() == expected["canonical_bundle_sha256"]
    # Decode the historical bytes directly, not a freshly reconstructed shape.
    rules = build_compiled_rules(
        json.loads(canonical_json(expected["runtime_bundle"])),
        binding_hash=expected["runtime_hash"],
        engine_rules_version=1,
    )
    assert rules.engine_rules_version == 1
    assert rules.lore == {}
    assert rules.interactions == {}
