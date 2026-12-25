"""why a note ended, what took its place, and the words that ended it

What ended before keeps no reason: nothing says whether it changed or was to be forgotten."""

import sqlalchemy as sa

from alembic import op

revision = "0015"
down_revision = "0014"


def upgrade() -> None:
    op.add_column("notes", sa.Column("ended_as", sa.String(12)))
    op.add_column("notes", sa.Column("replaced_by", sa.BigInteger()))
    quote = sa.Column("end_quote", sa.String(500), server_default="", nullable=False)
    op.add_column("notes", quote)


def downgrade() -> None:
    for name in ("end_quote", "replaced_by", "ended_as"):
        op.drop_column("notes", name)
