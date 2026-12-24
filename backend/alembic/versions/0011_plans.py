"""plans"""

import sqlalchemy as sa

from alembic import op

revision = "0011"
down_revision = "0010"


def upgrade() -> None:
    op.create_table(
        "plans",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=20), nullable=False),
        sa.Column("topic", sa.String(length=20), nullable=True),
        sa.Column("until", sa.Date(), nullable=True),
        sa.Column("target", sa.Numeric(14, 3), nullable=True),
        sa.Column("unit", sa.String(length=10), nullable=True),
        sa.Column("down", sa.Boolean(), nullable=True),
        sa.Column("weekly", sa.SmallInteger(), nullable=True),
        sa.Column("follows", sa.String(length=60), nullable=True),
        sa.Column("start", sa.Numeric(14, 3), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_as", sa.String(length=10), nullable=True),
        sa.CheckConstraint("target IS NULL OR weekly IS NULL", name=op.f("ck_plans_counted")),
        sa.CheckConstraint("(target IS NULL) = (unit IS NULL)", name=op.f("ck_plans_unit")),
        sa.CheckConstraint("follows IS NULL OR target IS NOT NULL", name=op.f("ck_plans_follows")),
        sa.CheckConstraint("(ended_at IS NULL) = (ended_as IS NULL)", name=op.f("ck_plans_ended")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_plans_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_plans")),
    )
    op.create_index("ix_plans_user_id", "plans", ["user_id"])
    op.create_index(
        "uq_plans_user_id_follows",
        "plans",
        ["user_id", "follows"],
        unique=True,
        postgresql_where=sa.text("ended_at IS NULL AND follows IS NOT NULL"),
    )
    op.create_table(
        "plan_steps",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("plan_id", sa.BigInteger(), nullable=False),
        sa.Column("text", sa.String(length=60), nullable=False),
        sa.Column("place", sa.Integer(), nullable=False),
        sa.Column("done_on", sa.Date(), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["plan_id"], ["plans.id"], name=op.f("fk_plan_steps_plan_id_plans"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_plan_steps")),
    )
    op.create_index("ix_plan_steps_plan_id", "plan_steps", ["plan_id"])
    op.create_table(
        "plan_marks",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("plan_id", sa.BigInteger(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("value", sa.Numeric(14, 3), nullable=False),
        sa.Column("sets", sa.Boolean(), nullable=False),
        sa.Column("text", sa.String(length=60), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["plan_id"], ["plans.id"], name=op.f("fk_plan_marks_plan_id_plans"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_plan_marks")),
    )
    op.create_index("ix_plan_marks_plan_id", "plan_marks", ["plan_id"])


def downgrade() -> None:
    op.execute("DELETE FROM changes WHERE kind LIKE 'plans.%'")
    op.drop_table("plan_marks")
    op.drop_table("plan_steps")
    op.drop_table("plans")
