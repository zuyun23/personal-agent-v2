"""when a note was told once more"""

import sqlalchemy as sa

from alembic import op

revision = "0016"
down_revision = "0015"


def upgrade() -> None:
    op.add_column("notes", sa.Column("last_said_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("notes", "last_said_at")
