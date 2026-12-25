"""notes of what the user would like to do some day

To go back to the version before, run `alembic downgrade 0018` with this version first: the older
one does not know this step and does not start on what it leaves."""

import sqlalchemy as sa

from alembic import op

revision = "0019"
down_revision = "0018"


def upgrade() -> None:
    # The default stays: the version before writes notes without it.
    idea = sa.Column("idea", sa.Boolean(), server_default=sa.false(), nullable=False)
    op.add_column("notes", idea)


def downgrade() -> None:
    # Without it they would be kept for good, as if they were settled.
    op.execute("UPDATE notes SET ended_at = now() WHERE idea AND ended_at IS NULL")
    op.drop_column("notes", "idea")
