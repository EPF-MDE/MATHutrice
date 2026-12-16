import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "exercice",
        sa.Column("exercice_id", sa.Uuid(), nullable=False),
        sa.Column("statement", sa.String(), nullable=False),
        sa.Column("solution", sa.String(), nullable=False),
        sa.Column("generated_at", sa.DateTime(), nullable=False),
        sa.Column("hints", sa.String(), nullable=True),
        sa.PrimaryKeyConstraint("exercice_id"),
        if_not_exists=True,
    )
    op.create_table(
        "notion",
        sa.Column("notion_id", sa.Uuid(), nullable=False),
        sa.Column("referentiel_key", sa.String(length=100), nullable=False),
        sa.Column("title", sa.String(length=100), nullable=False),
        sa.Column("description", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("notion_id"),
        sa.UniqueConstraint("referentiel_key"),
        if_not_exists=True,
    )
    op.create_table(
        "user_",
        sa.Column("sso_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("last_active", sa.DateTime(), nullable=True),
        sa.Column("role", sa.String(length=50), nullable=False),
        sa.Column("email", sa.String(length=100), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.PrimaryKeyConstraint("sso_id"),
        sa.UniqueConstraint("email"),
        if_not_exists=True,
    )
    op.create_table(
        "competence",
        sa.Column("competence_id", sa.Uuid(), nullable=False),
        sa.Column("referentiel_code", sa.String(length=50), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("level", sa.String(length=50), nullable=False),
        sa.Column("notion_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["notion_id"], ["notion.notion_id"]),
        sa.PrimaryKeyConstraint("competence_id"),
        sa.UniqueConstraint("referentiel_code"),
        if_not_exists=True,
    )
    op.create_table(
        "conversation",
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("context_type", sa.String(length=50), nullable=False),
        sa.Column("status", sa.String(length=50), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("title", sa.String(length=100), nullable=False),
        sa.Column("notion_id", sa.Uuid(), nullable=True),
        sa.Column("sso_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["notion_id"], ["notion.notion_id"]),
        sa.ForeignKeyConstraint(["sso_id"], ["user_.sso_id"]),
        sa.PrimaryKeyConstraint("conversation_id"),
        if_not_exists=True,
    )
    op.create_table(
        "module_recommendation",
        sa.Column("recommendation_id", sa.Uuid(), nullable=False),
        sa.Column("sso_id", sa.Uuid(), nullable=False),
        sa.Column("notion_source_id", sa.Uuid(), nullable=False),
        sa.Column("notion_lacunaire_id", sa.Uuid(), nullable=False),
        sa.Column("notion_lacunaire_nom", sa.String(length=200), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["notion_lacunaire_id"], ["notion.notion_id"]),
        sa.ForeignKeyConstraint(["notion_source_id"], ["notion.notion_id"]),
        sa.ForeignKeyConstraint(["sso_id"], ["user_.sso_id"]),
        sa.PrimaryKeyConstraint("recommendation_id"),
        sa.UniqueConstraint("sso_id", "notion_source_id", "notion_lacunaire_id", name="module_recommendation_user_source_lacunaire_unique"),
        if_not_exists=True,
    )
    op.create_table(
        "notion_progress",
        sa.Column("progress_id", sa.Uuid(), nullable=False),
        sa.Column("sso_id", sa.Uuid(), nullable=False),
        sa.Column("notion_id", sa.Uuid(), nullable=False),
        sa.Column("training_started", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["notion_id"], ["notion.notion_id"]),
        sa.ForeignKeyConstraint(["sso_id"], ["user_.sso_id"]),
        sa.PrimaryKeyConstraint("progress_id"),
        sa.UniqueConstraint("sso_id", "notion_id", name="notion_progress_user_notion_unique"),
        if_not_exists=True,
    )
    op.create_table(
        "session_history",
        sa.Column("session_history_id", sa.Uuid(), nullable=False),
        sa.Column("sso_id", sa.Uuid(), nullable=False),
        sa.Column("notion_id", sa.Uuid(), nullable=False),
        sa.Column("session_type", sa.String(length=50), nullable=False),
        sa.Column("score", sa.Numeric(precision=5, scale=2), nullable=False),
        sa.Column("correct_count", sa.Integer(), nullable=False),
        sa.Column("total_count", sa.Integer(), nullable=False),
        sa.Column("qcm_correct", sa.Integer(), nullable=False),
        sa.Column("qcm_total", sa.Integer(), nullable=False),
        sa.Column("qro_correct", sa.Integer(), nullable=False),
        sa.Column("qro_total", sa.Integer(), nullable=False),
        sa.Column("sbs_correct", sa.Integer(), nullable=False),
        sa.Column("sbs_total", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("ended_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["notion_id"], ["notion.notion_id"]),
        sa.ForeignKeyConstraint(["sso_id"], ["user_.sso_id"]),
        sa.PrimaryKeyConstraint("session_history_id"),
        if_not_exists=True,
    )
    op.create_index(
        "idx_session_history_user_notion_ended",
        "session_history",
        ["sso_id", "notion_id", "ended_at"],
        if_not_exists=True,
    )
    op.create_table(
        "generer",
        sa.Column("competence_id", sa.Uuid(), nullable=False),
        sa.Column("exercice_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["competence_id"], ["competence.competence_id"]),
        sa.ForeignKeyConstraint(["exercice_id"], ["exercice.exercice_id"]),
        sa.PrimaryKeyConstraint("competence_id", "exercice_id"),
        if_not_exists=True,
    )
    op.create_table(
        "message",
        sa.Column("message_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=50), nullable=False),
        sa.Column("content", sa.String(), nullable=False),
        sa.Column("sent_at", sa.DateTime(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversation.conversation_id"]),
        sa.PrimaryKeyConstraint("message_id"),
        if_not_exists=True,
    )
    op.create_table(
        "progression",
        sa.Column("progression_id", sa.Uuid(), nullable=False),
        sa.Column("score", sa.Numeric(precision=3, scale=2), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.Column("level", sa.String(length=50), nullable=False),
        sa.Column("attempts_count", sa.Integer(), nullable=False),
        sa.Column("competence_id", sa.Uuid(), nullable=False),
        sa.Column("sso_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["competence_id"], ["competence.competence_id"]),
        sa.ForeignKeyConstraint(["sso_id"], ["user_.sso_id"]),
        sa.PrimaryKeyConstraint("progression_id"),
        sa.UniqueConstraint("sso_id", "competence_id", name="progression_user_competence_unique"),
        if_not_exists=True,
    )
