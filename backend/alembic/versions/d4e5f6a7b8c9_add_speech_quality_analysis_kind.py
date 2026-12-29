"""speech_quality_scores.analysis_kind 追加 (質問/答弁の区別)

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
"""
import sqlalchemy as sa
from alembic import op

revision = "d4e5f6a7b8c9"
down_revision = "c3d4e5f6a7b8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "speech_quality_scores",
        sa.Column(
            "analysis_kind",
            sa.String(length=20),
            nullable=False,
            server_default="question",
        ),
    )
    op.create_index(
        "ix_speech_quality_scores_analysis_kind",
        "speech_quality_scores",
        ["analysis_kind"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_speech_quality_scores_analysis_kind", table_name="speech_quality_scores"
    )
    op.drop_column("speech_quality_scores", "analysis_kind")
