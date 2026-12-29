"""what old talks are about, to find them by it

It is worked out again from the messages at any time. To go back to the version before, run
`alembic downgrade 0019` with this version first: the older one does not know this step."""

import sqlalchemy as sa

from alembic import op

revision = "0020"
down_revision = "0019"


def upgrade() -> None:
    op.create_table(
        "talk_meanings",
        sa.Column("question_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("made_by", sa.String(80), nullable=False),
        sa.Column("vector", sa.LargeBinary(), nullable=False),
        sa.ForeignKeyConstraint(
            ["question_id"],
            ["messages.id"],
            name=op.f("fk_talk_meanings_question_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_talk_meanings_user_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("question_id", name=op.f("pk_talk_meanings")),
    )
    op.create_index("ix_talk_meanings_user_id", "talk_meanings", ["user_id"])


def downgrade() -> None:
    op.drop_table("talk_meanings")
