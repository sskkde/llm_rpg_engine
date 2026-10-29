from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import Column, String, Integer, Float, DateTime, JSON, Boolean, Text, ForeignKey, UniqueConstraint, Index
from sqlalchemy.orm import relationship
from sqlalchemy.dialects.postgresql import UUID, ARRAY

from .database import Base

import uuid


def generate_uuid():
    return str(uuid.uuid4())


class WorldModel(Base):
    __tablename__ = "worlds"

    id = Column(String, primary_key=True, default=generate_uuid)
    code = Column(String, nullable=False, unique=True)
    name = Column(String, nullable=False)
    genre = Column(String, nullable=True)
    lore_summary = Column(Text, nullable=True)
    status = Column(String, default="active")
    created_at = Column(DateTime, default=datetime.now)
    # P10-C Phase 3: Story Editor metadata fields (nullable, additive)
    story_package_version_id = Column(String, ForeignKey("story_package_versions.id"), nullable=True)
    world_book_json = Column(JSON, nullable=True)
    calendar_json = Column(JSON, nullable=True)
    ruleset_json = Column(JSON, nullable=True)
    starter_location_id = Column(String, ForeignKey("locations.id"), nullable=True)
    editor_metadata_json = Column(JSON, nullable=True)

    chapters = relationship("ChapterModel", back_populates="world")
    locations = relationship("LocationModel", back_populates="world", foreign_keys="LocationModel.world_id")
    npc_templates = relationship("NPCTemplateModel", back_populates="world")
    item_templates = relationship("ItemTemplateModel", back_populates="world")
    quest_templates = relationship("QuestTemplateModel", back_populates="world")
    prompt_templates = relationship("PromptTemplateModel", back_populates="world")
    factions = relationship("FactionModel", back_populates="world")
    plot_beats = relationship("PlotBeatModel", back_populates="world")


class ChapterModel(Base):
    __tablename__ = "chapters"

    id = Column(String, primary_key=True, default=generate_uuid)
    world_id = Column(String, ForeignKey("worlds.id"), nullable=False)
    chapter_no = Column(Integer, nullable=False)
    name = Column(String, nullable=False)
    summary = Column(Text, nullable=True)
    start_conditions = Column(JSON, default=dict)
    created_at = Column(DateTime, default=datetime.now)
    # P10-C Story Editor authoring fields (nullable, additive)
    entry_conditions_json = Column(JSON, nullable=True)
    exit_conditions_json = Column(JSON, nullable=True)
    end_conditions_json = Column(JSON, nullable=True)
    timeline_json = Column(JSON, nullable=True)
    tags_json = Column(JSON, nullable=True)
    schema_json = Column(JSON, nullable=True)
    estimated_playtime_minutes = Column(Integer, nullable=True)

    world = relationship("WorldModel", back_populates="chapters")
    locations = relationship("LocationModel", back_populates="chapter")

    __table_args__ = (UniqueConstraint("world_id", "chapter_no"),)


class LocationModel(Base):
    __tablename__ = "locations"

    id = Column(String, primary_key=True, default=generate_uuid)
    world_id = Column(String, ForeignKey("worlds.id"), nullable=False)
    chapter_id = Column(String, ForeignKey("chapters.id"), nullable=True)
    code = Column(String, nullable=False)
    name = Column(String, nullable=False)
    tags = Column(JSON, default=list)
    description = Column(Text, nullable=True)
    access_rules = Column(JSON, default=dict)
    created_at = Column(DateTime, default=datetime.now)
    # P10-C Phase 3: Story Editor metadata fields (nullable, additive)
    parent_location_id = Column(String, ForeignKey("locations.id"), nullable=True)
    location_type = Column(String, nullable=True)
    environment_json = Column(JSON, nullable=True)
    discovery_rules_json = Column(JSON, nullable=True)
    scene_hooks_json = Column(JSON, nullable=True)

    world = relationship("WorldModel", back_populates="locations", foreign_keys=[world_id])
    chapter = relationship("ChapterModel", back_populates="locations")


class NPCTemplateModel(Base):
    __tablename__ = "npc_templates"

    id = Column(String, primary_key=True, default=generate_uuid)
    world_id = Column(String, ForeignKey("worlds.id"), nullable=False)
    code = Column(String, nullable=False)
    name = Column(String, nullable=False)
    role_type = Column(String, nullable=True)
    public_identity = Column(Text, nullable=True)
    hidden_identity = Column(Text, nullable=True)
    personality = Column(Text, nullable=True)
    speech_style = Column(Text, nullable=True)
    appearance = Column(Text, nullable=True)
    goals = Column(JSON, default=list)
    created_at = Column(DateTime, default=datetime.now)
    # P10-C Phase 1: Memory-first foundation columns (nullable, default-safe)
    is_major_npc = Column(Boolean, nullable=True, default=False)
    memory_profile_json = Column(JSON, nullable=True)
    seed_memory_bundle_json = Column(JSON, nullable=True)
    # P10-C Phase 3: Story Editor metadata fields (nullable, additive)
    appearance_json = Column(JSON, nullable=True)
    body_features_json = Column(JSON, nullable=True)
    baseline_stats_json = Column(JSON, nullable=True)
    speech_profile_json = Column(JSON, nullable=True)
    personality_traits_json = Column(JSON, nullable=True)
    background_bio = Column(Text, nullable=True)
    decision_profile_json = Column(JSON, nullable=True)
    initial_location_id = Column(String, ForeignKey("locations.id"), nullable=True)
    faction_id = Column(String, ForeignKey("factions.id"), nullable=True)
    portrait_asset_id = Column(String, nullable=True)

    world = relationship("WorldModel", back_populates="npc_templates")
    session_npc_states = relationship("SessionNPCStateModel", back_populates="npc_template")


class ItemTemplateModel(Base):
    __tablename__ = "item_templates"

    id = Column(String, primary_key=True, default=generate_uuid)
    world_id = Column(String, ForeignKey("worlds.id"), nullable=False)
    code = Column(String, nullable=False)
    name = Column(String, nullable=False)
    item_type = Column(String, nullable=True)
    rarity = Column(String, default="common")
    effects_json = Column(JSON, default=dict)
    description = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.now)
    # P10-C Story Editor authoring fields (nullable, additive)
    stackable_flag = Column(Boolean, nullable=True)
    durability_max = Column(Integer, nullable=True)
    equip_slot = Column(String, nullable=True)
    stat_modifiers_json = Column(JSON, nullable=True)
    use_effects_json = Column(JSON, nullable=True)
    ownership_rules_json = Column(JSON, nullable=True)
    visibility_rules_json = Column(JSON, nullable=True)
    price_json = Column(JSON, nullable=True)
    crafting_json = Column(JSON, nullable=True)
    lore_text = Column(Text, nullable=True)

    world = relationship("WorldModel", back_populates="item_templates")
    inventory_items = relationship("SessionInventoryItemModel", back_populates="item_template")


class QuestTemplateModel(Base):
    __tablename__ = "quest_templates"

    id = Column(String, primary_key=True, default=generate_uuid)
    world_id = Column(String, ForeignKey("worlds.id"), nullable=False)
    code = Column(String, nullable=False)
    name = Column(String, nullable=False)
    quest_type = Column(String, nullable=True)
    summary = Column(Text, nullable=True)
    visibility = Column(String, default="hidden")
    created_at = Column(DateTime, default=datetime.now)
    # P10-C Story Editor authoring fields (nullable, additive)
    trigger_conditions_json = Column(JSON, nullable=True)
    availability_conditions_json = Column(JSON, nullable=True)
    fail_conditions_json = Column(JSON, nullable=True)
    rewards_json = Column(JSON, nullable=True)
    branching_json = Column(JSON, nullable=True)
    deadline_json = Column(JSON, nullable=True)
    repeatable_flag = Column(Boolean, nullable=True)
    step_conditions_json = Column(JSON, nullable=True)

    world = relationship("WorldModel", back_populates="quest_templates")
    quest_steps = relationship("QuestStepModel", back_populates="quest_template")
    quest_states = relationship("SessionQuestStateModel", back_populates="quest_template")


class QuestStepModel(Base):
    __tablename__ = "quest_steps"

    id = Column(String, primary_key=True, default=generate_uuid)
    quest_template_id = Column(String, ForeignKey("quest_templates.id"), nullable=False)
    step_no = Column(Integer, nullable=False)
    objective = Column(Text, nullable=False)
    success_conditions = Column(JSON, default=dict)
    fail_conditions = Column(JSON, default=dict)
    created_at = Column(DateTime, default=datetime.now)

    quest_template = relationship("QuestTemplateModel", back_populates="quest_steps")

    __table_args__ = (UniqueConstraint("quest_template_id", "step_no"),)


class EventTemplateModel(Base):
    __tablename__ = "event_templates"

    id = Column(String, primary_key=True, default=generate_uuid)
    world_id = Column(String, ForeignKey("worlds.id"), nullable=True)
    code = Column(String, nullable=False)
    name = Column(String, nullable=False)
    event_type = Column(String, nullable=True)
    trigger_conditions = Column(JSON, default=dict)
    effects = Column(JSON, default=dict)
    created_at = Column(DateTime, default=datetime.now)
    # P10-C Phase 3: Story Editor metadata fields (nullable, additive)
    npc_memory_write_policy_json = Column(JSON, nullable=True)
    reveal_rules_json = Column(JSON, nullable=True)

    scheduled_events = relationship("ScheduledEventModel", back_populates="event_template")


class PromptTemplateModel(Base):
    __tablename__ = "prompt_templates"

    id = Column(String, primary_key=True, default=generate_uuid)
    world_id = Column(String, ForeignKey("worlds.id"), nullable=True)
    prompt_type = Column(String, nullable=False)
    version = Column(String, default="1.0")
    content = Column(Text, nullable=False)
    enabled_flag = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.now)
    # P10-C Phase 3: Story Editor metadata fields (nullable, additive)
    editor_notes = Column(Text, nullable=True)
    variable_schema_json = Column(JSON, nullable=True)

    world = relationship("WorldModel", back_populates="prompt_templates")
    llm_stage_results = relationship("LLMStageResultModel", back_populates="prompt_template")


class UserModel(Base):
    __tablename__ = "users"

    id = Column(String, primary_key=True, default=generate_uuid)
    username = Column(String, nullable=False, unique=True)
    email = Column(String, nullable=True, unique=True)
    password_hash = Column(String, nullable=True)
    is_admin = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=datetime.now)
    last_login_at = Column(DateTime, nullable=True)

    save_slots = relationship("SaveSlotModel", back_populates="user")
    sessions = relationship("SessionModel", back_populates="user")


class SystemSettingsModel(Base):
    __tablename__ = "system_settings"

    id = Column(String, primary_key=True, default=generate_uuid)
    provider_mode = Column(String, default="auto", nullable=False)
    default_model = Column(String, default="gpt-4", nullable=True)
    temperature = Column(Float, default=0.7, nullable=False)
    max_tokens = Column(Integer, default=2000, nullable=False)
    registration_enabled = Column(Boolean, default=True, nullable=False)
    maintenance_mode = Column(Boolean, default=False, nullable=False)
    debug_enabled = Column(Boolean, default=True, nullable=False)
    openai_api_key_encrypted = Column(Text, nullable=True)
    openai_api_key_last4 = Column(String, nullable=True)
    secret_updated_at = Column(DateTime, nullable=True)
    secret_cleared_at = Column(DateTime, nullable=True)
    custom_base_url = Column(String, nullable=True)
    custom_api_key_encrypted = Column(Text, nullable=True)
    custom_api_key_last4 = Column(String, nullable=True)
    custom_secret_updated_at = Column(DateTime, nullable=True)
    custom_secret_cleared_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)
    updated_by_user_id = Column(String, ForeignKey("users.id"), nullable=True)


class SaveSlotModel(Base):
    __tablename__ = "save_slots"

    id = Column(String, primary_key=True, default=generate_uuid)
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    slot_number = Column(Integer, nullable=False)
    name = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.now)

    user = relationship("UserModel", back_populates="save_slots")
    sessions = relationship("SessionModel", back_populates="save_slot")

    __table_args__ = (UniqueConstraint("user_id", "slot_number"),)


class SessionModel(Base):
    __tablename__ = "sessions"

    id = Column(String, primary_key=True, default=generate_uuid)
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    save_slot_id = Column(String, ForeignKey("save_slots.id"), nullable=True)
    world_id = Column(String, ForeignKey("worlds.id"), nullable=False)
    current_chapter_id = Column(String, ForeignKey("chapters.id"), nullable=True)
    status = Column(String, default="active")
    started_at = Column(DateTime, default=datetime.now)
    last_played_at = Column(DateTime, default=datetime.now)

    user = relationship("UserModel", back_populates="sessions")
    save_slot = relationship("SaveSlotModel", back_populates="sessions")
    session_state = relationship("SessionStateModel", back_populates="session", uselist=False)
    player_state = relationship("SessionPlayerStateModel", back_populates="session", uselist=False)
    npc_states = relationship("SessionNPCStateModel", back_populates="session")
    inventory_items = relationship("SessionInventoryItemModel", back_populates="session")
    quest_states = relationship("SessionQuestStateModel", back_populates="session")
    event_logs = relationship("EventLogModel", back_populates="session")
    memory_summaries = relationship("MemorySummaryModel", back_populates="session")
    memory_facts = relationship("MemoryFactModel", back_populates="session")
    model_call_logs = relationship("ModelCallLogModel", back_populates="session")
    combat_sessions = relationship("CombatSessionModel", back_populates="session")
    scheduled_events = relationship("ScheduledEventModel", back_populates="session")
    turn_transactions = relationship("TurnTransactionModel", back_populates="session")
    npc_memory_scopes = relationship("NPCMemoryScopeModel", back_populates="session")
    npc_beliefs = relationship("NPCBeliefModel", back_populates="session")
    npc_private_memories = relationship("NPCPrivateMemoryModel", back_populates="session")
    npc_secrets = relationship("NPCSecretModel", back_populates="session")
    npc_relationship_memories = relationship("NPCRelationshipMemoryModel", back_populates="session")
    # P10-C Phase 1: lineage/owner metadata (nullable, additive)
    playthrough_instance_id = Column(
        String,
        ForeignKey(
            "playthrough_instances.id",
            use_alter=True,
            name="fk_sessions_playthrough_instance_id",
        ),
        nullable=True,
    )
    story_package_version_id = Column(String, ForeignKey("story_package_versions.id"), nullable=True)
    entry_snapshot_id = Column(
        String,
        ForeignKey(
            "instance_snapshots.id",
            use_alter=True,
            name="fk_sessions_entry_snapshot_id",
        ),
        nullable=True,
    )
    resume_snapshot_id = Column(
        String,
        ForeignKey(
            "instance_snapshots.id",
            use_alter=True,
            name="fk_sessions_resume_snapshot_id",
        ),
        nullable=True,
    )
    session_type = Column(String, nullable=True)
    runtime_status = Column(String, nullable=True)


class StoryPackageVersionModel(Base):
    __tablename__ = "story_package_versions"

    id = Column(String, primary_key=True, default=generate_uuid)
    story_package_id = Column(String, nullable=False)
    version = Column(String, nullable=False)
    status = Column(String, default="draft")
    world_id = Column(String, ForeignKey("worlds.id"), nullable=True)
    manifest_json = Column(JSON, default=dict)
    editor_schema_version = Column(String, nullable=True)
    source_hash = Column(String, nullable=True)
    published_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)
    # Phase 4 content_v1 runtime bundle fields (nullable by design).
    runtime_bundle_json = Column(JSON, nullable=True)
    runtime_hash = Column(String(64), nullable=True)
    runtime_schema_version = Column(Integer, nullable=True)
    # Engine rules version for bundle schema 2 (MVP authoring). NULL means the
    # legacy rules 1 semantics; it is never rewritten after publish.
    engine_rules_version = Column(Integer, nullable=True)

    __table_args__ = (
        UniqueConstraint("story_package_id", "version"),
        Index("idx_spv_story_package_id", "story_package_id"),
        Index("idx_spv_status", "status"),
    )


class ContentAuthoringDraftModel(Base):
    """A database-persisted authoring draft; never the published manifest.

    The draft document is the editable truth for authors. Publishing captures
    the document once, validates and compiles it into an immutable story
    package version; the published SPV manifest is never edited in place.
    """

    __tablename__ = "content_authoring_drafts"

    id = Column(String, primary_key=True, default=generate_uuid)
    title = Column(String, nullable=False)
    document_json = Column(JSON, nullable=False)
    revision = Column(Integer, nullable=False, default=1)
    author_id = Column(String, ForeignKey("users.id"), nullable=True)
    source_version_id = Column(String, ForeignKey("story_package_versions.id"), nullable=True)
    last_published_version_id = Column(String, ForeignKey("story_package_versions.id"), nullable=True)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    __table_args__ = (
        Index("idx_content_authoring_drafts_author", "author_id"),
        Index("idx_content_authoring_drafts_source", "source_version_id"),
    )


class PlaythroughInstanceModel(Base):
    __tablename__ = "playthrough_instances"

    id = Column(String, primary_key=True, default=generate_uuid)
    story_package_version_id = Column(String, ForeignKey("story_package_versions.id"), nullable=True)
    world_id = Column(String, ForeignKey("worlds.id"), nullable=False)
    user_id = Column(String, ForeignKey("users.id"), nullable=True)
    root_session_id = Column(
        String,
        ForeignKey(
            "sessions.id",
            use_alter=True,
            name="fk_playthrough_instances_root_session_id",
        ),
        nullable=True,
    )
    baseline_snapshot_id = Column(
        String,
        ForeignKey(
            "instance_snapshots.id",
            use_alter=True,
            name="fk_playthrough_instances_baseline_snapshot_id",
        ),
        nullable=True,
    )
    current_snapshot_id = Column(
        String,
        ForeignKey(
            "instance_snapshots.id",
            use_alter=True,
            name="fk_playthrough_instances_current_snapshot_id",
        ),
        nullable=True,
    )
    current_turn_no = Column(Integer, default=0)
    instance_status = Column(String, default="active")
    config_json = Column(JSON, default=dict)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    __table_args__ = (
        Index("idx_pi_world_id", "world_id"),
        Index("idx_pi_user_id", "user_id"),
        Index("idx_pi_root_session_id", "root_session_id"),
        Index("idx_pi_status", "instance_status"),
    )


class InstanceSnapshotModel(Base):
    __tablename__ = "instance_snapshots"

    id = Column(String, primary_key=True, default=generate_uuid)
    playthrough_instance_id = Column(String, ForeignKey("playthrough_instances.id"), nullable=False)
    session_id = Column(String, ForeignKey("sessions.id"), nullable=False)
    snapshot_kind = Column(String, nullable=False)
    turn_no = Column(Integer, default=0)
    source_transaction_id = Column(
        String,
        ForeignKey(
            "turn_transactions.id",
            use_alter=True,
            name="fk_instance_snapshots_source_transaction_id",
        ),
        nullable=True,
    )
    snapshot_json = Column(JSON, default=dict)
    checksum = Column(String, nullable=True)
    parent_snapshot_id = Column(String, ForeignKey("instance_snapshots.id"), nullable=True)
    created_at = Column(DateTime, default=datetime.now)

    __table_args__ = (
        Index("idx_is_playthrough_instance_id", "playthrough_instance_id"),
        Index("idx_is_session_id", "session_id"),
        Index("idx_is_snapshot_kind", "playthrough_instance_id", "snapshot_kind"),
    )


class SessionStateModel(Base):
    __tablename__ = "session_states"

    id = Column(String, primary_key=True, default=generate_uuid)
    session_id = Column(String, ForeignKey("sessions.id"), nullable=False, unique=True)
    current_time = Column(String, nullable=True)
    time_phase = Column(String, nullable=True)
    current_location_id = Column(String, ForeignKey("locations.id"), nullable=True)
    active_mode = Column(String, default="exploration")
    global_flags_json = Column(JSON, default=dict)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    session = relationship("SessionModel", back_populates="session_state")


class SessionPlayerStateModel(Base):
    __tablename__ = "session_player_states"

    id = Column(String, primary_key=True, default=generate_uuid)
    session_id = Column(String, ForeignKey("sessions.id"), nullable=False, unique=True)
    realm_stage = Column(String, default="炼气一层")
    hp = Column(Integer, default=100)
    max_hp = Column(Integer, default=100)
    stamina = Column(Integer, default=100)
    spirit_power = Column(Integer, default=100)
    relation_bias_json = Column(JSON, default=dict)
    conditions_json = Column(JSON, default=list)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    session = relationship("SessionModel", back_populates="player_state")


class SessionNPCStateModel(Base):
    __tablename__ = "session_npc_states"

    id = Column(String, primary_key=True, default=generate_uuid)
    session_id = Column(String, ForeignKey("sessions.id"), nullable=False)
    npc_template_id = Column(String, ForeignKey("npc_templates.id"), nullable=False)
    current_location_id = Column(String, ForeignKey("locations.id"), nullable=True)
    trust_score = Column(Integer, default=50)
    suspicion_score = Column(Integer, default=0)
    status_flags = Column(JSON, default=dict)
    short_memory_summary = Column(Text, nullable=True)
    hidden_plan_state = Column(Text, nullable=True)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    session = relationship("SessionModel", back_populates="npc_states")
    npc_template = relationship("NPCTemplateModel", back_populates="session_npc_states")

    __table_args__ = (UniqueConstraint("session_id", "npc_template_id"),)


class SessionInventoryItemModel(Base):
    __tablename__ = "session_inventory_items"

    id = Column(String, primary_key=True, default=generate_uuid)
    session_id = Column(String, ForeignKey("sessions.id"), nullable=False)
    item_template_id = Column(String, ForeignKey("item_templates.id"), nullable=False)
    owner_type = Column(String, default="player")
    owner_ref_id = Column(String, nullable=True)
    quantity = Column(Integer, default=1)
    durability = Column(Integer, nullable=True)
    bound_flag = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.now)
    # Phase 4 content_v1 instance identity (nullable by design).
    instance_key = Column(String, nullable=True)

    session = relationship("SessionModel", back_populates="inventory_items")
    item_template = relationship("ItemTemplateModel", back_populates="inventory_items")

    __table_args__ = (
        UniqueConstraint(
            "session_id",
            "instance_key",
            name="uq_session_inventory_items_session_instance_key",
        ),
    )


class SessionQuestStateModel(Base):
    __tablename__ = "session_quest_states"

    id = Column(String, primary_key=True, default=generate_uuid)
    session_id = Column(String, ForeignKey("sessions.id"), nullable=False)
    quest_template_id = Column(String, ForeignKey("quest_templates.id"), nullable=False)
    current_step_no = Column(Integer, default=1)
    progress_json = Column(JSON, default=dict)
    status = Column(String, default="active")
    last_updated_at = Column(DateTime, default=datetime.now)
    player_visibility = Column(String(20), default="hidden")  # hidden | discovered | archived
    revealed_at = Column(DateTime, nullable=True)
    reveal_source_event_id = Column(String, nullable=True)
    last_revealed_step_no = Column(Integer, nullable=True)

    session = relationship("SessionModel", back_populates="quest_states")
    quest_template = relationship("QuestTemplateModel", back_populates="quest_states")


class SessionEventFlagModel(Base):
    __tablename__ = "session_event_flags"

    id = Column(String, primary_key=True, default=generate_uuid)
    session_id = Column(String, ForeignKey("sessions.id"), nullable=False)
    flag_key = Column(String, nullable=False)
    flag_value = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.now)

    __table_args__ = (UniqueConstraint("session_id", "flag_key"),)


class EventLogModel(Base):
    __tablename__ = "event_logs"

    id = Column(String, primary_key=True, default=generate_uuid)
    session_id = Column(String, ForeignKey("sessions.id"), nullable=False)
    turn_no = Column(Integer, nullable=False)
    event_type = Column(String, nullable=False)
    input_text = Column(Text, nullable=True)
    structured_action = Column(JSON, nullable=True)
    result_json = Column(JSON, nullable=True)
    narrative_text = Column(Text, nullable=True)
    occurred_at = Column(DateTime, default=datetime.now)

    session = relationship("SessionModel", back_populates="event_logs")
    combat_sessions = relationship("CombatSessionModel", back_populates="trigger_event")
    memory_facts = relationship("MemoryFactModel", back_populates="source_event")

    __table_args__ = (
        Index("idx_event_logs_session_turn", "session_id", "turn_no"),
        UniqueConstraint("session_id", "turn_no", "event_type", name="uq_event_logs_session_turn_type"),
    )


class MemorySummaryModel(Base):
    __tablename__ = "memory_summaries"

    id = Column(String, primary_key=True, default=generate_uuid)
    session_id = Column(String, ForeignKey("sessions.id"), nullable=False)
    scope_type = Column(String, nullable=False)
    scope_ref_id = Column(String, nullable=True)
    summary_text = Column(Text, nullable=False)
    source_turn_range = Column(JSON, nullable=True)
    importance_score = Column(Float, default=0.5)
    embedding = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=datetime.now)

    session = relationship("SessionModel", back_populates="memory_summaries")


class MemoryFactModel(Base):
    __tablename__ = "memory_facts"

    id = Column(String, primary_key=True, default=generate_uuid)
    session_id = Column(String, ForeignKey("sessions.id"), nullable=False)
    fact_type = Column(String, nullable=False)
    subject_ref = Column(String, nullable=True)
    fact_key = Column(String, nullable=False)
    fact_value = Column(Text, nullable=True)
    confidence = Column(Float, default=1.0)
    source_event_id = Column(String, ForeignKey("event_logs.id"), nullable=True)
    embedding = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=datetime.now)
    # Phase 4 content_v1 provenance and deduplication fields (nullable by design).
    source_game_event_id = Column(
        String,
        ForeignKey("game_events.id", name="fk_memory_facts_source_game_event_id"),
        nullable=True,
    )
    derivation_key = Column(String, nullable=True)

    session = relationship("SessionModel", back_populates="memory_facts")
    source_event = relationship("EventLogModel", back_populates="memory_facts")

    __table_args__ = (
        Index("idx_memory_facts_lookup", "session_id", "fact_type", "subject_ref"),
        UniqueConstraint(
            "session_id",
            "subject_ref",
            "derivation_key",
            name="uq_memory_facts_session_subject_derivation",
        ),
    )


class ModelCallLogModel(Base):
    __tablename__ = "model_call_logs"

    id = Column(String, primary_key=True, default=generate_uuid)
    session_id = Column(String, ForeignKey("sessions.id"), nullable=False)
    turn_no = Column(Integer, nullable=False)
    provider = Column(String, nullable=True)
    model_name = Column(String, nullable=True)
    prompt_type = Column(String, nullable=True)
    input_tokens = Column(Integer, nullable=True)
    output_tokens = Column(Integer, nullable=True)
    cost_estimate = Column(Float, nullable=True)
    latency_ms = Column(Integer, nullable=True)
    request_payload = Column(JSON, nullable=True)
    response_payload = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=datetime.now)

    session = relationship("SessionModel", back_populates="model_call_logs")

    __table_args__ = (Index("idx_model_calls_lookup", "session_id", "turn_no", "prompt_type"),)


class ModelCallAuditLogModel(Base):
    __tablename__ = "model_call_audit_logs"

    call_id = Column(String, primary_key=True)
    session_id = Column(String, nullable=False, index=True)
    turn_no = Column(Integer, nullable=False)
    provider = Column(String, nullable=True)
    model_name = Column(String, nullable=True)
    prompt_type = Column(String, nullable=True)
    input_tokens = Column(Integer, default=0)
    output_tokens = Column(Integer, default=0)
    total_tokens = Column(Integer, default=0)
    cost_estimate = Column(Float, nullable=True)
    latency_ms = Column(Integer, default=0)
    success = Column(Boolean, default=True)
    error_message = Column(Text, nullable=True)
    context_build_id = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.now)

    __table_args__ = (
        Index("idx_audit_logs_session", "session_id"),
        Index("idx_audit_logs_session_turn", "session_id", "turn_no"),
    )


class ProposalAuditLogModel(Base):
    __tablename__ = "proposal_audit_logs"

    audit_id = Column(String, primary_key=True)
    session_id = Column(String, nullable=True, index=True)
    turn_no = Column(Integer, nullable=False)
    proposal_type = Column(String, nullable=True)
    payload_json = Column(JSON, default=dict)
    created_at = Column(DateTime, default=datetime.now)

    __table_args__ = (
        Index("idx_proposal_audit_logs_session", "session_id"),
        Index("idx_proposal_audit_logs_session_turn", "session_id", "turn_no"),
    )


class ContextBuildAuditLogModel(Base):
    __tablename__ = "context_build_audit_logs"

    build_id = Column(String, primary_key=True)
    session_id = Column(String, nullable=False, index=True)
    turn_no = Column(Integer, nullable=False)
    perspective_type = Column(String, nullable=True)
    payload_json = Column(JSON, default=dict)
    created_at = Column(DateTime, default=datetime.now)

    __table_args__ = (
        Index("idx_ctx_build_audit_logs_session", "session_id"),
        Index("idx_ctx_build_audit_logs_session_turn", "session_id", "turn_no"),
    )


class ValidationAuditLogModel(Base):
    __tablename__ = "validation_audit_logs"

    validation_id = Column(String, primary_key=True)
    session_id = Column(String, nullable=False, index=True)
    turn_no = Column(Integer, nullable=False)
    validation_type = Column(String, nullable=True)
    payload_json = Column(JSON, default=dict)
    created_at = Column(DateTime, default=datetime.now)

    __table_args__ = (
        Index("idx_validation_audit_logs_session", "session_id"),
        Index("idx_validation_audit_logs_session_turn", "session_id", "turn_no"),
    )


class TurnAuditLogModel(Base):
    __tablename__ = "turn_audit_logs"

    audit_id = Column(String, primary_key=True)
    session_id = Column(String, nullable=False, index=True)
    turn_no = Column(Integer, nullable=False)
    payload_json = Column(JSON, default=dict)
    created_at = Column(DateTime, default=datetime.now)

    __table_args__ = (
        Index("idx_turn_audit_logs_session", "session_id"),
        Index("idx_turn_audit_logs_session_turn", "session_id", "turn_no"),
    )


class ErrorAuditLogModel(Base):
    __tablename__ = "error_audit_logs"

    error_id = Column(String, primary_key=True)
    session_id = Column(String, nullable=True, index=True)
    error_type = Column(String, nullable=True)
    payload_json = Column(JSON, default=dict)
    created_at = Column(DateTime, default=datetime.now)

    __table_args__ = (
        Index("idx_error_audit_logs_session", "session_id"),
    )


class CombatSessionModel(Base):
    __tablename__ = "combat_sessions"

    id = Column(String, primary_key=True, default=generate_uuid)
    session_id = Column(String, ForeignKey("sessions.id"), nullable=False)
    trigger_event_id = Column(String, ForeignKey("event_logs.id"), nullable=True)
    location_id = Column(String, ForeignKey("locations.id"), nullable=True)
    combat_status = Column(String, default="active")
    winner = Column(String, nullable=True)
    started_at = Column(DateTime, default=datetime.now)
    ended_at = Column(DateTime, nullable=True)

    session = relationship("SessionModel", back_populates="combat_sessions")
    trigger_event = relationship("EventLogModel", back_populates="combat_sessions")
    combat_rounds = relationship("CombatRoundModel", back_populates="combat_session")


class CombatRoundModel(Base):
    __tablename__ = "combat_rounds"

    id = Column(String, primary_key=True, default=generate_uuid)
    combat_session_id = Column(String, ForeignKey("combat_sessions.id"), nullable=False)
    round_no = Column(Integer, nullable=False)
    initiative_order_json = Column(JSON, default=list)
    round_summary = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.now)

    combat_session = relationship("CombatSessionModel", back_populates="combat_rounds")
    combat_actions = relationship("CombatActionModel", back_populates="combat_round")


class CombatActionModel(Base):
    __tablename__ = "combat_actions"

    id = Column(String, primary_key=True, default=generate_uuid)
    combat_round_id = Column(String, ForeignKey("combat_rounds.id"), nullable=False)
    actor_type = Column(String, nullable=False)
    actor_ref_id = Column(String, nullable=False)
    action_type = Column(String, nullable=False)
    action_payload_json = Column(JSON, default=dict)
    resolution_json = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=datetime.now)

    combat_round = relationship("CombatRoundModel", back_populates="combat_actions")


class ScheduledEventModel(Base):
    __tablename__ = "scheduled_events"

    id = Column(String, primary_key=True, default=generate_uuid)
    session_id = Column(String, ForeignKey("sessions.id"), nullable=False)
    event_template_id = Column(String, ForeignKey("event_templates.id"), nullable=True)
    trigger_time = Column(DateTime, nullable=True)
    trigger_conditions_json = Column(JSON, default=dict)
    status = Column(String, default="pending")
    created_at = Column(DateTime, default=datetime.now)

    session = relationship("SessionModel", back_populates="scheduled_events")
    event_template = relationship("EventTemplateModel", back_populates="scheduled_events")

    __table_args__ = (Index("idx_scheduled_events_lookup", "session_id", "trigger_time", "status"),)


class TurnTransactionModel(Base):
    __tablename__ = "turn_transactions"

    id = Column(String, primary_key=True, default=generate_uuid)
    session_id = Column(String, ForeignKey("sessions.id"), nullable=False)
    turn_no = Column(Integer, nullable=False)
    idempotency_key = Column(String, nullable=False)
    request_fingerprint = Column(String, nullable=True)
    lease_expires_at = Column(DateTime, nullable=True)
    fencing_generation = Column(Integer, nullable=True)
    attempt_history_json = Column(JSON, nullable=True)
    status = Column(String, nullable=False)
    player_input = Column(Text, nullable=True)
    world_time_before = Column(String, nullable=True)
    world_time_after = Column(String, nullable=True)
    started_at = Column(DateTime, nullable=False)
    committed_at = Column(DateTime, nullable=True)
    aborted_at = Column(DateTime, nullable=True)
    error_json = Column(JSON, nullable=True)
    # Fact-commit deadline (admission time + 90s) for new-profile claims only.
    # NULL keeps the legacy unlimited-lease semantics for old claims.
    fact_deadline_at = Column(DateTime, nullable=True)

    session = relationship("SessionModel", back_populates="turn_transactions")
    game_events = relationship("GameEventModel", back_populates="transaction")
    state_deltas = relationship("StateDeltaModel", back_populates="transaction")
    llm_stage_results = relationship("LLMStageResultModel", back_populates="transaction")
    validation_reports = relationship("ValidationReportModel", back_populates="transaction")

    __table_args__ = (
        UniqueConstraint("session_id", "turn_no"),
        UniqueConstraint("session_id", "idempotency_key", name="uq_turn_transactions_session_key"),
        Index("idx_turn_transactions_session", "session_id", "turn_no"),
        Index("idx_turn_transactions_status", "session_id", "status"),
    )


class GameEventModel(Base):
    __tablename__ = "game_events"

    id = Column(String, primary_key=True, default=generate_uuid)
    transaction_id = Column(String, ForeignKey("turn_transactions.id"), nullable=False)
    session_id = Column(String, ForeignKey("sessions.id"), nullable=False)
    turn_no = Column(Integer, nullable=False)
    event_type = Column(String, nullable=False)
    actor_id = Column(String, nullable=True)
    target_ids_json = Column(JSON, nullable=True)
    visibility_scope = Column(String, nullable=True)
    public_payload_json = Column(JSON, nullable=True)
    private_payload_json = Column(JSON, nullable=True)
    result_json = Column(JSON, nullable=True)
    occurred_at = Column(DateTime, nullable=False)

    transaction = relationship("TurnTransactionModel", back_populates="game_events")
    state_deltas = relationship("StateDeltaModel", back_populates="source_event")

    __table_args__ = (
        Index("idx_game_events_transaction", "transaction_id"),
        Index("idx_game_events_session_turn", "session_id", "turn_no"),
        Index("idx_game_events_type", "session_id", "event_type"),
    )


class StateDeltaModel(Base):
    __tablename__ = "state_deltas"

    id = Column(String, primary_key=True, default=generate_uuid)
    transaction_id = Column(String, ForeignKey("turn_transactions.id"), nullable=False)
    source_event_id = Column(String, ForeignKey("game_events.id"), nullable=False)
    session_id = Column(String, ForeignKey("sessions.id"), nullable=False)
    turn_no = Column(Integer, nullable=False)
    path = Column(String, nullable=False)
    operation = Column(String, nullable=False)
    old_value_json = Column(JSON, nullable=True)
    new_value_json = Column(JSON, nullable=True)
    visibility_scope = Column(String, nullable=True)
    validation_status = Column(String, nullable=True)
    created_at = Column(DateTime, nullable=False)

    transaction = relationship("TurnTransactionModel", back_populates="state_deltas")
    source_event = relationship("GameEventModel", back_populates="state_deltas")

    __table_args__ = (
        Index("idx_state_deltas_transaction", "transaction_id"),
        Index("idx_state_deltas_session_turn", "session_id", "turn_no"),
        Index("idx_state_deltas_path", "session_id", "path"),
    )


class LLMStageResultModel(Base):
    __tablename__ = "llm_stage_results"

    id = Column(String, primary_key=True, default=generate_uuid)
    transaction_id = Column(String, ForeignKey("turn_transactions.id"), nullable=False)
    session_id = Column(String, ForeignKey("sessions.id"), nullable=False)
    turn_no = Column(Integer, nullable=False)
    stage_name = Column(String, nullable=False)
    provider = Column(String, nullable=True)
    model = Column(String, nullable=True)
    prompt_template_id = Column(String, ForeignKey("prompt_templates.id"), nullable=True)
    request_payload_ref = Column(String, nullable=True)
    raw_output_ref = Column(String, nullable=True)
    parsed_proposal_json = Column(JSON, nullable=True)
    accepted = Column(Boolean, nullable=True)
    fallback_reason = Column(String, nullable=True)
    validation_errors_json = Column(JSON, nullable=True)
    latency_ms = Column(Integer, nullable=True)
    provider_mode = Column(String, nullable=True)
    default_model = Column(String, nullable=True)
    config_source = Column(String, nullable=True)
    fallback_used = Column(Boolean, nullable=True, default=False)
    created_at = Column(DateTime, nullable=False)

    transaction = relationship("TurnTransactionModel", back_populates="llm_stage_results")
    prompt_template = relationship("PromptTemplateModel", back_populates="llm_stage_results")

    __table_args__ = (
        Index("idx_llm_stage_results_transaction", "transaction_id"),
        Index("idx_llm_stage_results_session_turn", "session_id", "turn_no"),
        Index("idx_llm_stage_results_stage", "session_id", "stage_name"),
    )


class ValidationReportModel(Base):
    __tablename__ = "validation_reports"

    id = Column(String, primary_key=True, default=generate_uuid)
    transaction_id = Column(String, ForeignKey("turn_transactions.id"), nullable=False)
    session_id = Column(String, ForeignKey("sessions.id"), nullable=False)
    turn_no = Column(Integer, nullable=False)
    scope = Column(String, nullable=False)
    target_ref_id = Column(String, nullable=True)
    is_valid = Column(Boolean, nullable=False)
    errors_json = Column(JSON, nullable=True)
    warnings_json = Column(JSON, nullable=True)
    created_at = Column(DateTime, nullable=False)

    transaction = relationship("TurnTransactionModel", back_populates="validation_reports")

    __table_args__ = (
        Index("idx_validation_reports_transaction", "transaction_id"),
        Index("idx_validation_reports_session_turn", "session_id", "turn_no"),
    )


class NPCMemoryScopeModel(Base):
    __tablename__ = "npc_memory_scopes"

    id = Column(String, primary_key=True, default=generate_uuid)
    session_id = Column(String, ForeignKey("sessions.id"), nullable=False)
    npc_id = Column(String, nullable=False)
    npc_template_id = Column(String, ForeignKey("npc_templates.id"), nullable=True)
    profile_json = Column(JSON, nullable=True)
    forget_curve_json = Column(JSON, nullable=True)
    # P10-C Phase 4: Memory-first retrieval bookkeeping (nullable, additive)
    latest_summary_id = Column(String, nullable=True)
    active_digest_text = Column(Text, nullable=True)
    memory_count = Column(Integer, nullable=True, default=0)
    last_compacted_turn = Column(Integer, nullable=True, default=0)
    retrieval_profile_json = Column(JSON, nullable=True)
    prompt_budget_json = Column(JSON, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)

    session = relationship("SessionModel", back_populates="npc_memory_scopes")
    npc_template = relationship("NPCTemplateModel")

    __table_args__ = (
        UniqueConstraint("session_id", "npc_id"),
        Index("idx_npc_memory_scopes_session", "session_id"),
        Index("idx_npc_memory_scopes_npc", "session_id", "npc_id"),
    )


class NPCBeliefModel(Base):
    __tablename__ = "npc_beliefs"

    id = Column(String, primary_key=True, default=generate_uuid)
    session_id = Column(String, ForeignKey("sessions.id"), nullable=False)
    npc_id = Column(String, nullable=False)
    belief_type = Column(String, nullable=False)
    content = Column(Text, nullable=False)
    confidence = Column(Float, nullable=False, default=0.5)
    truth_status = Column(String, nullable=False, default="unknown")
    source_event_id = Column(String, nullable=True)
    created_turn = Column(Integer, nullable=False)
    last_updated_turn = Column(Integer, nullable=False)
    embedding = Column(JSON, nullable=True)
    # Structured content beliefs (engine rules 2). Legacy rows keep all four
    # columns NULL: they are never backfilled, certified, or cleaned up.
    content_claim_ref = Column(String, nullable=True)
    content_value_json = Column(JSON, nullable=True)
    # Real GameEvent source for a correction; NULL for initialization beliefs.
    source_game_event_id = Column(String, ForeignKey("game_events.id"), nullable=True)

    session = relationship("SessionModel", back_populates="npc_beliefs")

    __table_args__ = (
        Index("idx_npc_beliefs_session", "session_id"),
        Index("idx_npc_beliefs_npc", "session_id", "npc_id"),
        Index("idx_npc_beliefs_type", "session_id", "belief_type"),
        UniqueConstraint("session_id", "npc_id", "content_claim_ref", name="uq_npc_beliefs_content_claim"),
    )


class NPCPrivateMemoryModel(Base):
    __tablename__ = "npc_private_memories"

    id = Column(String, primary_key=True, default=generate_uuid)
    session_id = Column(String, ForeignKey("sessions.id"), nullable=False)
    npc_id = Column(String, nullable=False)
    npc_template_id = Column(String, ForeignKey("npc_templates.id"), nullable=True)
    # Legacy fields (preserved for backward compatibility)
    memory_type = Column(String, nullable=False)
    content = Column(Text, nullable=False)
    source_event_ids_json = Column(JSON, nullable=True)
    entities_json = Column(JSON, nullable=True)
    importance = Column(Float, nullable=False, default=0.5)
    emotional_weight = Column(Float, nullable=False, default=0.0)
    confidence = Column(Float, nullable=False, default=1.0)
    current_strength = Column(Float, nullable=False, default=1.0)
    created_turn = Column(Integer, nullable=False)
    last_accessed_turn = Column(Integer, nullable=False)
    recall_count = Column(Integer, nullable=False, default=0)
    embedding = Column(JSON, nullable=True)
    # P10-C Phase 4: First-person / source-bound fields (nullable, additive)
    memory_kind = Column(String, nullable=True)
    memory_text = Column(Text, nullable=True)
    short_summary = Column(Text, nullable=True)
    knowledge_source = Column(String, nullable=True)
    source_id = Column(String, nullable=True)
    source_ref = Column(String, nullable=True)
    source_turn_no = Column(Integer, nullable=True)
    salience = Column(Float, nullable=True)
    visibility = Column(String, nullable=True)
    status = Column(String, nullable=True, default="active")
    tags_json = Column(JSON, nullable=True)
    entity_refs_json = Column(JSON, nullable=True)
    location_id = Column(String, ForeignKey("locations.id"), nullable=True)
    world_time_text = Column(String, nullable=True)
    world_time_json = Column(JSON, nullable=True)
    checksum = Column(String, nullable=True)
    superseded_by = Column(String, nullable=True)
    contradicts_memory_ids_json = Column(JSON, nullable=True)
    recall_policy_json = Column(JSON, nullable=True)
    created_at = Column(DateTime, nullable=True, default=datetime.now)
    updated_at = Column(DateTime, nullable=True, default=datetime.now, onupdate=datetime.now)
    # Phase 4 content_v1 derivation identity (nullable by design).
    derivation_key = Column(String, nullable=True)

    session = relationship("SessionModel", back_populates="npc_private_memories")
    npc_template = relationship("NPCTemplateModel")
    location = relationship("LocationModel")

    __table_args__ = (
        Index("idx_npc_private_memories_session", "session_id"),
        Index("idx_npc_private_memories_npc", "session_id", "npc_id"),
        Index("idx_npc_private_memories_type", "session_id", "memory_type"),
        Index("idx_npc_private_memories_kind_status", "session_id", "npc_id", "memory_kind", "status"),
        Index("idx_npc_private_memories_source_turn", "session_id", "npc_id", "source_turn_no"),
        UniqueConstraint(
            "session_id",
            "npc_id",
            "derivation_key",
            name="uq_npc_private_memories_session_npc_derivation",
        ),
    )


class NPCSecretModel(Base):
    __tablename__ = "npc_secrets"

    id = Column(String, primary_key=True, default=generate_uuid)
    session_id = Column(String, ForeignKey("sessions.id"), nullable=False)
    npc_id = Column(String, nullable=False)
    content = Column(Text, nullable=False)
    willingness_to_reveal = Column(Float, nullable=False, default=0.1)
    reveal_conditions_json = Column(JSON, nullable=True)
    status = Column(String, nullable=False, default="hidden")
    created_at = Column(DateTime, nullable=False, default=datetime.now)

    session = relationship("SessionModel", back_populates="npc_secrets")

    __table_args__ = (
        Index("idx_npc_secrets_session", "session_id"),
        Index("idx_npc_secrets_npc", "session_id", "npc_id"),
        Index("idx_npc_secrets_status", "session_id", "status"),
    )


class NPCRelationshipMemoryModel(Base):
    __tablename__ = "npc_relationship_memories"

    id = Column(String, primary_key=True, default=generate_uuid)
    session_id = Column(String, ForeignKey("sessions.id"), nullable=False)
    npc_id = Column(String, nullable=False)
    target_id = Column(String, nullable=False)
    content = Column(Text, nullable=False)
    impact_json = Column(JSON, nullable=True)
    source_event_id = Column(String, nullable=True)
    created_turn = Column(Integer, nullable=False)

    session = relationship("SessionModel", back_populates="npc_relationship_memories")

    __table_args__ = (
        Index("idx_npc_relationship_memories_session", "session_id"),
        Index("idx_npc_relationship_memories_npc", "session_id", "npc_id"),
        Index("idx_npc_relationship_memories_target", "session_id", "npc_id", "target_id"),
    )


class FactionModel(Base):
    __tablename__ = "factions"

    id = Column(String, primary_key=True, default=generate_uuid)
    logical_id = Column(String, nullable=False)
    world_id = Column(String, ForeignKey("worlds.id"), nullable=False)
    name = Column(String, nullable=False)
    ideology = Column(JSON, default=dict)
    goals = Column(JSON, default=list)
    relationships = Column(JSON, default=list)
    visibility = Column(String, default="public")
    status = Column(String, default="active")
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    world = relationship("WorldModel", back_populates="factions")

    __table_args__ = (
        UniqueConstraint("world_id", "logical_id"),
        Index("idx_factions_world", "world_id"),
    )


class PlotBeatModel(Base):
    __tablename__ = "plot_beats"

    id = Column(String, primary_key=True, default=generate_uuid)
    logical_id = Column(String, nullable=False)
    world_id = Column(String, ForeignKey("worlds.id"), nullable=False)
    title = Column(String, nullable=False)
    conditions = Column(JSON, default=list)
    effects = Column(JSON, default=list)
    priority = Column(Integer, default=0)
    visibility = Column(String, default="conditional")
    status = Column(String, default="pending")
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    world = relationship("WorldModel", back_populates="plot_beats")

    __table_args__ = (
        UniqueConstraint("world_id", "logical_id"),
        Index("idx_plot_beats_world", "world_id"),
        Index("idx_plot_beats_status", "world_id", "status"),
    )


class AssetModel(Base):
    """Asset model for tracking generated media assets (portraits, scenes, bgm, sfx).

    Uses STRING IDs only - NO foreign key constraints to game entity tables.
    This allows assets to reference entities that may not exist yet or may have been deleted.
    """
    __tablename__ = "assets"

    id = Column(String, primary_key=True, default=generate_uuid)
    asset_id = Column(String, unique=True, nullable=False, index=True)
    asset_type = Column(String, nullable=False, index=True)
    status = Column(String, nullable=False, index=True, default="pending")
    owner_entity_id = Column(String, nullable=True, index=True)
    owner_entity_type = Column(String, nullable=True)
    session_id = Column(String, nullable=True, index=True)
    world_id = Column(String, nullable=True, index=True)
    scene_id = Column(String, nullable=True, index=True)
    provider_name = Column(String, nullable=True)
    request_params = Column(JSON, default=dict)
    cache_key = Column(String, unique=True, nullable=True, index=True)
    result_url = Column(String, nullable=True)
    error_message = Column(Text, nullable=True)
    metadata_json = Column(JSON, default=dict)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    __table_args__ = (
        Index("idx_assets_cache_key", "cache_key"),
        Index("idx_assets_session_type", "session_id", "asset_type"),
        Index("idx_assets_owner", "owner_entity_id", "owner_entity_type"),
    )


class AssetGenerationJobModel(Base):
    """Job queue model for async asset generation.

    Uses STRING IDs only - NO foreign key constraints to game entity tables.
    This allows jobs to reference entities that may not exist yet or may have been deleted.
    """
    __tablename__ = "asset_generation_jobs"

    id = Column(String, primary_key=True, default=generate_uuid)
    job_id = Column(String, unique=True, nullable=False, index=True)
    asset_id = Column(String, nullable=True, index=True)
    session_id = Column(String, nullable=True, index=True)
    asset_type = Column(String, nullable=False, index=True)
    status = Column(String, nullable=False, index=True, default="pending")
    provider_name = Column(String, nullable=True, index=True)
    request_json = Column(JSON, default=dict)
    cache_key = Column(String, nullable=True, index=True)
    attempt_count = Column(Integer, default=0)
    max_attempts = Column(Integer, default=3)
    priority = Column(Integer, default=100)
    error_message = Column(Text, nullable=True)
    last_error_type = Column(String, nullable=True)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    cancelled_at = Column(DateTime, nullable=True)
    next_retry_at = Column(DateTime, nullable=True)
    lease_owner = Column(String, nullable=True, index=True)
    lease_expires_at = Column(DateTime, nullable=True, index=True)
    heartbeat_at = Column(DateTime, nullable=True)
    dead_lettered_at = Column(DateTime, nullable=True, index=True)
    dead_letter_reason = Column(Text, nullable=True)
    provider_request_id = Column(String, nullable=True, index=True)
    estimated_cost_usd = Column(Float, nullable=True)
    actual_cost_usd = Column(Float, nullable=True)
    rate_limit_bucket = Column(String, nullable=True, index=True)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    __table_args__ = (
        Index("idx_jobs_cache_key", "cache_key"),
        Index("idx_jobs_session_status", "session_id", "status"),
        Index("idx_jobs_status_priority", "status", "priority"),
        Index("idx_jobs_lease_expires_at", "lease_expires_at"),
        Index("idx_jobs_dead_lettered_at", "dead_lettered_at"),
        Index("idx_jobs_provider_request_id", "provider_request_id"),
        Index("idx_jobs_rate_limit_bucket", "rate_limit_bucket"),
    )


class AssetUsageLogModel(Base):
    __tablename__ = "asset_usage_logs"

    id = Column(String, primary_key=True, default=generate_uuid)
    usage_id = Column(String, unique=True, nullable=False)
    job_id = Column(String, nullable=True)
    asset_id = Column(String, nullable=True)
    session_id = Column(String, nullable=True, index=True)
    user_id = Column(String, nullable=True, index=True)
    provider_name = Column(String, nullable=True, index=True)
    asset_type = Column(String, nullable=True)
    operation = Column(String, nullable=True)
    input_units = Column(Float, nullable=True)
    output_units = Column(Float, nullable=True)
    estimated_cost_usd = Column(Float, nullable=True)
    actual_cost_usd = Column(Float, nullable=True)
    currency = Column(String, default="USD")
    status = Column(String, nullable=True)
    metadata_json = Column(JSON, default=dict)
    created_at = Column(DateTime, default=datetime.now)

    __table_args__ = (
        Index("idx_asset_usage_session", "session_id"),
        Index("idx_asset_usage_user", "user_id"),
        Index("idx_asset_usage_provider", "provider_name"),
        Index("idx_asset_usage_created_at", "created_at"),
    )


class AssetRateLimitEventModel(Base):
    __tablename__ = "asset_rate_limit_events"

    id = Column(String, primary_key=True, default=generate_uuid)
    event_id = Column(String, unique=True, nullable=False)
    user_id = Column(String, nullable=True, index=True)
    session_id = Column(String, nullable=True)
    provider_name = Column(String, nullable=True)
    bucket_key = Column(String, nullable=True, index=True)
    limit_type = Column(String, nullable=True)
    allowed = Column(Boolean, nullable=True)
    limit_value = Column(Integer, nullable=True)
    current_value = Column(Integer, nullable=True)
    reset_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.now)

    __table_args__ = (
        Index("idx_rate_limit_bucket", "bucket_key"),
        Index("idx_rate_limit_user", "user_id"),
        Index("idx_rate_limit_created_at", "created_at"),
    )
