"""what the user talks about"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0018"
down_revision = "0017"


def _user(table: str) -> sa.ForeignKeyConstraint:
    name = op.f(f"fk_{table}_user_id")
    return sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=name, ondelete="CASCADE")


def upgrade() -> None:
    op.create_table(
        "mentions",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("area", sa.String(10), nullable=False),
        sa.Column("things", postgresql.JSONB(), nullable=False),
        sa.Column("quote", sa.String(500), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mentions")),
        _user("mentions"),
    )
    op.create_index("ix_mentions_user_id_day", "mentions", ["user_id", "day"])
    op.create_table(
        "unheard",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("area", sa.String(10), nullable=False),
        sa.Column("thing", sa.String(20)),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_unheard")),
        _user("unheard"),
    )
    op.create_index(op.f("ix_unheard_user_id"), "unheard", ["user_id"])
    op.create_table(
        "hearings",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("on", sa.Boolean(), nullable=False),
        sa.Column("exchange", sa.BigInteger(), nullable=False),
        sa.Column("failures", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_hearings")),
        _user("hearings"),
    )


def downgrade() -> None:
    op.drop_table("hearings")
    op.drop_table("unheard")
    op.drop_table("mentions")
