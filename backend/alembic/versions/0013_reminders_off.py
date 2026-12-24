"""days on which a repeated reminder is not wanted"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0013"
down_revision = "0012"


def upgrade() -> None:
    column = sa.Column("off", postgresql.JSONB(), server_default="[]", nullable=False)
    op.add_column("reminders", column)
    op.alter_column("reminders", "off", server_default=None)


def downgrade() -> None:
    op.drop_column("reminders", "off")
