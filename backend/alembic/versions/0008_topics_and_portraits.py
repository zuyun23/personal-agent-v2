"""topics and portraits

Notes from before are sorted by the background work like new ones."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0008"
down_revision = "0007"


def upgrade() -> None:
    op.add_column("notes", sa.Column("topic", sa.String(length=20), nullable=True))
    op.add_column("notes", sa.Column("sorted_by", sa.String(length=10), nullable=True))
    op.create_table(
        "portraits",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("sentences", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("of", sa.String(length=64), nullable=False),
        sa.Column("made_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_portraits_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_portraits")),
    )


def downgrade() -> None:
    op.drop_table("portraits")
    op.drop_column("notes", "sorted_by")
    op.drop_column("notes", "topic")
