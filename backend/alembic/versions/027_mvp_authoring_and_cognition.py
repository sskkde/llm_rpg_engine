"""MVP authoring drafts and structured content cognition.

Revision ID: 027
Revises: 026

Pure additive migration: one new table, nullable columns, and NULL-compatible
constraints. Existing rows are never rewritten or cleaned up. Downgrade is only
verified on the dedicated test database and must never run against production
user data.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "027"
down_revision: Union[str, Sequence[str], None] = "026"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # StoryPackageVersionModel: engine rules version for bundle schema 2.
    op.add_column(
        "story_package_versions",
        sa.Column("engine_rules_version", sa.Integer(), nullable=True),
    )

    # ContentAuthoringDraftModel: database-persisted authoring drafts.
    op.create_table(
        "content_authoring_drafts",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("document_json", sa.JSON(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("author_id", sa.String(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column(
            "source_version_id", sa.String(), sa.ForeignKey("story_package_versions.id"), nullable=True
        ),
        sa.Column(
            "last_published_version_id", sa.String(), sa.ForeignKey("story_package_versions.id"), nullable=True
        ),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
    )
    op.create_index(
        "idx_content_authoring_drafts_author",
        "content_authoring_drafts",
        ["author_id"],
    )
    op.create_index(
        "idx_content_authoring_drafts_source",
        "content_authoring_drafts",
        ["source_version_id"],
    )

    # NPCBeliefModel: structured content beliefs. All four additions are
    # nullable so legacy rows stay exactly as they are.
    op.add_column("npc_beliefs", sa.Column("content_claim_ref", sa.String(), nullable=True))
    op.add_column("npc_beliefs", sa.Column("content_value_json", sa.JSON(), nullable=True))
    op.add_column(
        "npc_beliefs",
        sa.Column("source_game_event_id", sa.String(), nullable=True),
    )
    op.create_foreign_key(
        "fk_npc_beliefs_source_game_event_id",
        "npc_beliefs",
        "game_events",
        ["source_game_event_id"],
        ["id"],
    )
    op.create_unique_constraint(
        "uq_npc_beliefs_content_claim",
        "npc_beliefs",
        ["session_id", "npc_id", "content_claim_ref"],
    )

    # TurnTransactionModel: nullable fact-commit deadline for new-profile claims.
    op.add_column("turn_transactions", sa.Column("fact_deadline_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("turn_transactions", "fact_deadline_at")

    op.drop_constraint("uq_npc_beliefs_content_claim", "npc_beliefs", type_="unique")
    op.drop_constraint("fk_npc_beliefs_source_game_event_id", "npc_beliefs", type_="foreignkey")
    op.drop_column("npc_beliefs", "source_game_event_id")
    op.drop_column("npc_beliefs", "content_value_json")
    op.drop_column("npc_beliefs", "content_claim_ref")

    op.drop_index("idx_content_authoring_drafts_source", table_name="content_authoring_drafts")
    op.drop_index("idx_content_authoring_drafts_author", table_name="content_authoring_drafts")
    op.drop_table("content_authoring_drafts")

    op.drop_column("story_package_versions", "engine_rules_version")
