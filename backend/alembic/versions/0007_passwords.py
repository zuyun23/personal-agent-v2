"""passwords

From now on names are looked up tidied and in any case. Those from before are left as they are:
no version that was published could make any."""

import sqlalchemy as sa

from alembic import op

revision = "0007"
down_revision = "0006"


def upgrade() -> None:
    op.add_column("users", sa.Column("password_hash", sa.String(length=200), nullable=True))
    op.drop_constraint("uq_users_name", "users", type_="unique")
    op.create_index("uq_users_name", "users", [sa.text("lower(name)")], unique=True)


def downgrade() -> None:
    op.drop_index("uq_users_name", table_name="users")
    op.create_unique_constraint("uq_users_name", "users", ["name"])
    op.drop_column("users", "password_hash")
