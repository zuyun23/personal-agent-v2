"""notes that stay after their day, and yearly days of the user's own

To go back to the version before, run `alembic downgrade 0013` with this version first: the older
one does not know this step and does not start on what it leaves."""

import sqlalchemy as sa

from alembic import op

revision = "0014"
down_revision = "0013"


def upgrade() -> None:
    # The default stays: the version before writes notes without it.
    stays = sa.Column("stays", sa.Boolean(), server_default=sa.false(), nullable=False)
    op.add_column("notes", stays)
    op.alter_column("person_days", "person_id", nullable=True)
    op.create_index(
        "uq_person_days_own",
        "person_days",
        ["user_id", "what"],
        unique=True,
        postgresql_where=sa.text("person_id IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_person_days_own", "person_days")
    # Before, a day had to be somebody's.
    op.execute(
        "INSERT INTO people (id, user_id, name, created_at) "
        "SELECT gen_random_uuid(), user_id, '本人', now() FROM person_days "
        "WHERE person_id IS NULL GROUP BY user_id ON CONFLICT DO NOTHING"
    )
    op.execute(
        "UPDATE person_days d SET person_id = p.id FROM people p "
        "WHERE d.person_id IS NULL AND p.user_id = d.user_id AND p.name = '本人'"
    )
    op.alter_column("person_days", "person_id", nullable=False)
    op.drop_column("notes", "stays")
