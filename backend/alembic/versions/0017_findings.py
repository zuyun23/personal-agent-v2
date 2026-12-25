"""what the payments show, and whether a line of a bill was paid to a person"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0017"
down_revision = "0016"

TIME = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.add_column("payment_notices", sa.Column("person", sa.Boolean()))
    op.create_table(
        "findings",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("text", sa.String(60), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("tool", sa.String(10), nullable=False),
        sa.Column("asked", postgresql.JSONB(), nullable=False),
        sa.Column("figures", sa.String(200), nullable=False),
        sa.Column("entries", postgresql.JSONB(), nullable=False),
        sa.Column("until", sa.Date(), nullable=False),
        sa.Column("holds", sa.Boolean(), nullable=False),
        sa.Column("made_at", TIME, nullable=False),
        sa.Column("confirmed_at", TIME),
        sa.Column("said", sa.String(60)),
        sa.Column("dropped_at", TIME),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_findings")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_findings_user_id"), ondelete="CASCADE"
        ),
    )
    op.create_index(op.f("ix_findings_user_id"), "findings", ["user_id"])
    op.create_table(
        "lookings",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("on", sa.Boolean(), nullable=False),
        sa.Column("change", sa.BigInteger(), nullable=False),
        sa.Column("notice", sa.BigInteger(), nullable=False),
        sa.Column("checked_change", sa.BigInteger(), nullable=False),
        sa.Column("checked_notice", sa.BigInteger(), nullable=False),
        sa.Column("looked_at", TIME),
        sa.Column("failures", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_lookings")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_lookings_user_id"), ondelete="CASCADE"
        ),
    )


def downgrade() -> None:
    op.drop_table("lookings")
    op.drop_table("findings")
    op.drop_column("payment_notices", "person")
