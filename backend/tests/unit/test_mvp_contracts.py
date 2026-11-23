"""MVP contracts: schema 3 compilation, frozen hash pairs, fingerprint, wire contract 3.

Red-light contract tests for the MVP authoring closure plan (W1). They pin the
schema 2 -> bundle 1 / rules 1 hash semantics and the new schema 3 -> bundle 2 /
rules 2 pair, plus the v2 structured-action fingerprint and contract 3 bounds.
"""

import asyncio
import hashlib
import json

import pytest

from llm_rpg.content.compiler import (
    canonical_json,
    compile_pack,
    compute_runtime_hash,
)
from llm_rpg.content.loader_v2 import compute_source_hash, load_pack_from_files
from llm_rpg.models.content_v2 import ContentV2Error
from llm_rpg.models.action_contract import (
    InspectIntentParamsV3,
    PlayerIntentV2,
    PlayerIntentV3,
    TalkIntentParamsV3,
    TakeIntentParams,
    UseIntentParams,
    WaitIntentParams,
)
from llm_rpg.core.turn_claim import compute_request_fingerprint
from llm_rpg.llm.proposal_pipeline import ProposalPipeline, ProposalConfig
from llm_rpg.llm.service import LLMResponse
from llm_rpg.llm.strict_contract import ContractReasonCode

import os

_PACK_ROOT = os.path.join(os.path.dirname(__file__), "..", "..", "..", "content_packs")


def _pack_files(name: str) -> dict[str, bytes]:
    root = os.path.abspath(os.path.join(_PACK_ROOT, name))
    files = {}
    for filename in sorted(os.listdir(root)):
        if filename.endswith(".yaml"):
            with open(os.path.join(root, filename), "rb") as handle:
                files[filename] = handle.read()
    return files


def _yaml_body(files: dict[str, bytes]):
    import yaml

    parsed = {}
    for name, content in files.items():
        parsed[name] = yaml.safe_load(content.decode("utf-8"))
    return parsed


# ---------------------------------------------------------------------------
# Frozen hash pairs
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("pack_name", ["misty_ford", "trial_micro_config"])
def test_schema2_packs_still_compile_to_bundle1_rules1(pack_name):
    """The schema 2 path is frozen: same loader, same versions, same hash input."""
    files = _pack_files(pack_name)
    pack = load_pack_from_files(files)
    compiled = compile_pack(pack, source_hash=compute_source_hash(files))
    assert compiled.bundle_schema_version == 1
    assert compiled.engine_rules_version == 1

    # Independent reconstruction of the frozen v1 hash input: sorted canonical
    # bundle without _source, hashed with the (1, 1) pair.
    body = {k: v for k, v in compiled.runtime_bundle.items() if k != "_source"}
    expected = hashlib.sha256(
        canonical_json(
            {
                "bundle": body,
                "bundle_schema_version": 1,
                "engine_rules_version": 1,
            }
        ).encode("utf-8")
    ).hexdigest()
    assert compiled.runtime_hash == expected
    # Default-argument hash computation stays the legacy v1 semantics.
    assert compute_runtime_hash(compiled.runtime_bundle) == compiled.runtime_hash
    # And the v1 pair is unaffected by the v2 constants.
    assert (
        compute_runtime_hash(
            compiled.runtime_bundle, bundle_schema_version=1, engine_rules_version=1
        )
        == compiled.runtime_hash
    )


def test_schema3_pack_compiles_to_bundle2_rules2():
    """The same chapter content pinned to source 3 still compiles to pair (2, 2).

    The shipped chapter now declares schema 4; downgrading only the manifest
    proves the frozen schema-3 semantics and hash input are unchanged and that
    the pair -- not the package name -- decides interpretation.
    """
    files = _pack_files("qingyun_trial_mvp")
    parsed = _yaml_body(files)
    assert parsed["pack.yaml"]["schema_version"] == 4
    parsed["pack.yaml"]["schema_version"] = 3
    import yaml

    files = {
        name: yaml.safe_dump(body, allow_unicode=True, sort_keys=False).encode("utf-8")
        for name, body in parsed.items()
    }
    pack = load_pack_from_files(files)
    compiled = compile_pack(pack, source_hash=compute_source_hash(files))
    assert compiled.bundle_schema_version == 2
    assert compiled.engine_rules_version == 2

    body = {k: v for k, v in compiled.runtime_bundle.items() if k != "_source"}
    expected = hashlib.sha256(
        canonical_json(
            {
                "bundle": body,
                "bundle_schema_version": 2,
                "engine_rules_version": 2,
            }
        ).encode("utf-8")
    ).hexdigest()
    assert compiled.runtime_hash == expected
    # Frozen cross-revision golden: the pre-rules-3 compiler (58b044c) produced
    # this exact digest for the same content, so the legacy pair cannot drift.
    assert compiled.runtime_hash == "8aa9374f8074cdfb3d3bb8f3d650dc9ee27e510dac761c5b3cb32f667e2f1542"
    # The new sections are carried into the bundle.
    for section in ("lore", "interactions", "initial_beliefs", "outcomes", "abilities", "events"):
        assert section in compiled.runtime_bundle
    # Deterministic recompilation.
    again = compile_pack(pack, source_hash=compute_source_hash(files))
    assert again.runtime_hash == compiled.runtime_hash


def test_schema4_pack_compiles_to_bundle3_rules3():
    files = _pack_files("qingyun_trial_mvp")
    parsed = _yaml_body(files)
    assert parsed["pack.yaml"]["schema_version"] == 4
    pack = load_pack_from_files(files)
    compiled = compile_pack(pack, source_hash=compute_source_hash(files))
    assert compiled.bundle_schema_version == 3
    assert compiled.engine_rules_version == 3

    body = {k: v for k, v in compiled.runtime_bundle.items() if k != "_source"}
    expected = hashlib.sha256(
        canonical_json(
            {
                "bundle": body,
                "bundle_schema_version": 3,
                "engine_rules_version": 3,
            }
        ).encode("utf-8")
    ).hexdigest()
    assert compiled.runtime_hash == expected
    for section in ("lore", "interactions", "initial_beliefs", "outcomes", "abilities", "events"):
        assert section in compiled.runtime_bundle
    again = compile_pack(pack, source_hash=compute_source_hash(files))
    assert again.runtime_hash == compiled.runtime_hash
    # The three frozen pairs never collide for the same body.
    assert len({
        compute_runtime_hash(compiled.runtime_bundle, bundle_schema_version=1, engine_rules_version=1),
        compute_runtime_hash(compiled.runtime_bundle, bundle_schema_version=2, engine_rules_version=2),
        compute_runtime_hash(compiled.runtime_bundle, bundle_schema_version=3, engine_rules_version=3),
    }) == 3


def test_schema3_hash_differs_from_v1_pair_for_same_content():
    """Bundle 2 / rules 2 never collide with the v1 pair for the same body."""
    body = {"world": {"id": "w"}}
    v1 = compute_runtime_hash(body, bundle_schema_version=1, engine_rules_version=1)
    v2 = compute_runtime_hash(body, bundle_schema_version=2, engine_rules_version=2)
    assert v1 != v2


def test_unsupported_schema_version_rejected():
    files = _pack_files("qingyun_trial_mvp")
    parsed = _yaml_body(files)
    parsed["pack.yaml"]["schema_version"] = 5
    import yaml

    broken = {
        name: yaml.safe_dump(body, allow_unicode=True).encode("utf-8")
        for name, body in parsed.items()
    }
    with pytest.raises(ContentV2Error) as excinfo:
        load_pack_from_files(broken)
    assert excinfo.value.code == "CONTENT_PACK_SCHEMA_UNSUPPORTED"


# ---------------------------------------------------------------------------
# Fingerprint semantics
# ---------------------------------------------------------------------------


def test_v1_fingerprint_bytes_unchanged():
    """No structured params: the exact legacy v1 payload bytes."""
    payload = {
        "protocol_version": "v1",
        "action": "去外门广场",
        "structured_params": {},
    }
    expected = hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    ).hexdigest()
    assert compute_request_fingerprint("去外门广场", None) == expected


def test_v2_fingerprint_includes_structured_params():
    structured = {"action_type": "wait", "params": {"duration_minutes": 3}}
    v2 = compute_request_fingerprint("等 3 分钟", structured, protocol_version="v2")
    v1 = compute_request_fingerprint("等 3 分钟", None)
    assert v2 != v1
    payload = {
        "protocol_version": "v2",
        "action": "等 3 分钟",
        "structured_params": {"action_type": "wait", "params": {"duration_minutes": 3}},
    }
    expected = hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    ).hexdigest()
    assert v2 == expected


# ---------------------------------------------------------------------------
# Wire contract 3
# ---------------------------------------------------------------------------


def test_contract_v3_wait_bounds():
    assert WaitIntentParams(action_type="wait").duration_minutes is None
    assert WaitIntentParams(action_type="wait", duration_minutes=1).duration_minutes == 1
    assert WaitIntentParams(action_type="wait", duration_minutes=60).duration_minutes == 60
    with pytest.raises(Exception):
        WaitIntentParams(action_type="wait", duration_minutes=0)
    with pytest.raises(Exception):
        WaitIntentParams(action_type="wait", duration_minutes=61)
    with pytest.raises(Exception):
        WaitIntentParams(action_type="wait", duration_minutes=1.5)
    with pytest.raises(Exception):
        WaitIntentParams(action_type="wait", duration_minutes=True)


def test_contract_v3_take_use_shapes():
    assert TakeIntentParams(action_type="take", target_item_id="trial_token").target_item_id == "trial_token"
    assert UseIntentParams(action_type="use").target_item_id is None
    intent = PlayerIntentV3.model_validate(
        {"contract_version": 3, "intent": {"action_type": "take", "target_item_id": "trial_token"}}
    )
    assert intent.intent.action_type == "take"
    with pytest.raises(Exception):
        PlayerIntentV3.model_validate({"contract_version": 2, "intent": {"action_type": "take"}})
    # A take without a target item is contract-shaped; authorization rejects it.
    PlayerIntentV3.model_validate({"contract_version": 3, "intent": {"action_type": "take"}})
    # Declared-unsupported actions keep their classification slot in v3.
    PlayerIntentV3.model_validate(
        {"contract_version": 3, "intent": {"action_type": "attack", "target": "x"}}
    )


def test_contract_v3_binds_inspection_and_evidence_to_stable_targets():
    inspect = PlayerIntentV3.model_validate({
        "contract_version": 3,
        "intent": {"action_type": "inspect", "interaction_id": "formation_archive"},
    })
    assert isinstance(inspect.intent, InspectIntentParamsV3)
    assert inspect.intent.interaction_id == "formation_archive"

    talk = PlayerIntentV3.model_validate({
        "contract_version": 3,
        "intent": {
            "action_type": "talk",
            "target_npc_id": "npc-session-id",
            "evidence_lore_id": "formation_flaw_evidence",
        },
    })
    assert isinstance(talk.intent, TalkIntentParamsV3)
    assert talk.intent.target_npc_id == "npc-session-id"
    assert talk.intent.evidence_lore_id == "formation_flaw_evidence"
    with pytest.raises(Exception):
        TalkIntentParamsV3(action_type="talk")
    with pytest.raises(Exception):
        InspectIntentParamsV3(
            action_type="inspect", interaction_id="formation_archive", target_npc_id="npc-session-id"
        )

    # V2 remains the frozen target-NPC-only inspect shape.
    with pytest.raises(Exception):
        PlayerIntentV2.model_validate({
            "contract_version": 2,
            "intent": {"action_type": "inspect", "interaction_id": "formation_archive"},
        })


def test_player_intent_pipeline_selects_v3_server_side_and_keeps_v2_default():
    class StaticLLM:
        def __init__(self, content):
            self.content = content
            self.messages = None
            self.kwargs = None

        async def generate(self, messages, **kwargs):
            self.messages = messages
            self.kwargs = kwargs
            return LLMResponse(content=self.content, model="static-test")

    context = {
        "current_location_code": "scriptorium",
        "current_location_id": "loc-scriptorium",
        "available_locations": [],
        "visible_npcs": [{"npc_id": "senior-session-id", "name": "Senior"}],
        "available_interactions": [
            {"id": "formation_archive", "name": "阵法档案", "action": "inspect"}
        ],
        "known_lore": [
            {"id": "formation_flaw_evidence", "name": "第七节点偏移"}
        ],
        "available_items": [],
    }
    v3_body = {
        "contract_version": 3,
        "intent": {"action_type": "inspect", "interaction_id": "formation_archive"},
        "needs_clarification": False,
        "clarification_question": None,
        "confidence": 0.9,
    }
    v3_llm = StaticLLM(json.dumps(v3_body, ensure_ascii=False))
    v3 = asyncio.run(ProposalPipeline(
        llm_service=v3_llm, config=ProposalConfig(timeout_seconds=1)
    ).generate_player_intent_production(
        "检查阵法档案", context,
        prompt_template_id="input_intent_v2",
        contract_version=3,
    ))
    assert v3.accepted
    assert isinstance(v3.contract, PlayerIntentV3)
    assert v3_llm.kwargs["template_id"] == "input_intent_v3"
    prompt_text = "\n".join(message.content for message in v3_llm.messages)
    assert "formation_archive" in prompt_text
    assert "formation_flaw_evidence" in prompt_text
    assert '"contract_version": 3' in prompt_text

    # The default call still selects the historical v2 prompt and validator.
    v2_body = {
        "contract_version": 2,
        "intent": {"action_type": "inspect"},
        "needs_clarification": False,
        "clarification_question": None,
        "confidence": 0.8,
    }
    v2_llm = StaticLLM(json.dumps(v2_body, ensure_ascii=False))
    v2 = asyncio.run(ProposalPipeline(
        llm_service=v2_llm, config=ProposalConfig(timeout_seconds=1)
    ).generate_player_intent_production("观察周围", context))
    assert v2.accepted
    assert isinstance(v2.contract, PlayerIntentV2)
    v2_prompt = "\n".join(message.content for message in v2_llm.messages)
    assert '"contract_version": 2' in v2_prompt
    assert "formation_archive" not in v2_prompt

    # The server-selected v3 validator refuses a model response claiming v2.
    wrong_version_llm = StaticLLM(json.dumps(v2_body, ensure_ascii=False))
    rejected = asyncio.run(ProposalPipeline(
        llm_service=wrong_version_llm, config=ProposalConfig(timeout_seconds=1)
    ).generate_player_intent_production("观察周围", context, contract_version=3))
    assert not rejected.accepted
    assert rejected.reason_code == ContractReasonCode.VERSION_MISMATCH.value
