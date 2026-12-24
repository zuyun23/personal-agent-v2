"""topics of one's own

Where a thing is shown is kept apart from the thing. What was sorted already keeps its place;
the rest is sorted by the background work."""

import sqlalchemy as sa

from alembic import op

revision = "0012"
down_revision = "0011"


def upgrade() -> None:
    op.create_table(
        "topics",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=12), nullable=False),
        sa.Column("about", sa.String(length=60), nullable=False),
        sa.Column("since", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_topics_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_topics")),
    )
    op.create_index("ix_topics_user_id", "topics", ["user_id"])
    op.create_table(
        "placements",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("key", sa.String(length=20), nullable=False),
        sa.Column("topic", sa.String(length=20), nullable=True),
        sa.Column("by", sa.String(length=10), nullable=False),
        sa.Column("seen", sa.DateTime(timezone=True), nullable=False),
        sa.Column("text", sa.String(length=32), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_placements_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", "key", name=op.f("pk_placements")),
    )
    op.execute(
        """
        INSERT INTO placements (user_id, key, topic, by, seen, text)
        SELECT user_id, 'n' || coalesce(root, id), topic, sorted_by,
               '2000-01-01T00:00:00Z', md5(text)
        FROM notes
        WHERE ended_at IS NULL AND sorted_by IS NOT NULL AND person_id IS NULL
        ON CONFLICT DO NOTHING
        """
    )
    op.execute(
        """
        INSERT INTO placements (user_id, key, topic, by, seen, text)
        SELECT user_id, 'g' || id, topic, 'model', '2000-01-01T00:00:00Z', md5(name)
        FROM plans
        WHERE topic IS NOT NULL
        """
    )
    op.drop_column("notes", "topic")
    op.drop_column("notes", "sorted_by")
    op.drop_column("plans", "topic")


def downgrade() -> None:
    op.add_column("plans", sa.Column("topic", sa.String(length=20), nullable=True))
    op.add_column("notes", sa.Column("sorted_by", sa.String(length=10), nullable=True))
    op.add_column("notes", sa.Column("topic", sa.String(length=20), nullable=True))
    op.execute(
        """
        UPDATE notes SET topic = p.topic, sorted_by = p.by FROM placements p
        WHERE p.user_id = notes.user_id AND p.key = 'n' || coalesce(notes.root, notes.id)
          AND notes.person_id IS NULL AND (p.topic IS NULL OR p.topic IN ('money', 'health'))
        """
    )
    op.execute(
        """
        UPDATE plans SET topic = p.topic FROM placements p
        WHERE p.user_id = plans.user_id AND p.key = 'g' || plans.id
          AND p.topic IN ('money', 'health')
        """
    )
    op.drop_table("placements")
    op.drop_table("topics")
