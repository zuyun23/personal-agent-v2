"""notes that stay after their day, and yearly days of the user's own

To go back to the version before, run `alembic downgrade 0013` with this version first: the older
one does not know this step and does not start on what it leaves."""

import sqlalchemy as sa

from alembic import op

revision = "0014"
down_revision = "0013"


# Until now a birthday of the user's own was kept as that of a person called one of these.
USER = """(
    '我', '自己', '本人', '用户', '对方', '用户自己', '用户本人', '对方自己', '对方本人'
)"""


def upgrade() -> None:
    # The default stays: the version before writes notes without it.
    stays = sa.Column("stays", sa.Boolean(), server_default=sa.false(), nullable=False)
    op.add_column("notes", stays)
    op.alter_column("person_days", "person_id", nullable=True)
    # One of each: the last told, and not one that was taken out if there is another.
    op.execute(
        "UPDATE person_days SET person_id = NULL WHERE id IN ("
        "SELECT DISTINCT ON (d.user_id, d.what) d.id FROM person_days d "
        f"JOIN people p ON p.id = d.person_id WHERE p.name IN {USER} "
        "ORDER BY d.user_id, d.what, d.ended_at IS NOT NULL, d.created_at DESC)"
    )
    # The others would go on telling of the birthday of somebody called 对方.
    op.execute(
        "UPDATE person_days d SET ended_at = now() FROM people p "
        f"WHERE p.id = d.person_id AND p.name IN {USER} AND d.ended_at IS NULL"
    )
    op.execute(
        f"UPDATE notes n SET person_id = NULL FROM people p "
        f"WHERE p.id = n.person_id AND p.name IN {USER}"
    )
    op.execute(f"UPDATE people SET relation = NULL WHERE name IN {USER}")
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
        "DELETE FROM person_days o USING people p, person_days d "
        "WHERE o.person_id = p.id AND p.name = '本人' "
        "AND d.person_id IS NULL AND d.user_id = p.user_id AND d.what = o.what"
    )
    op.execute(
        "UPDATE person_days d SET person_id = p.id FROM people p "
        "WHERE d.person_id IS NULL AND p.user_id = d.user_id AND p.name = '本人'"
    )
    op.alter_column("person_days", "person_id", nullable=False)
    op.drop_column("notes", "stays")
