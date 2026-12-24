"""bills"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0009"
down_revision = "0008"


def upgrade() -> None:
    op.create_table(
        "bills",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("app", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=True),
        sa.Column("first", sa.Date(), nullable=False),
        sa.Column("last", sa.Date(), nullable=False),
        sa.Column("until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_bills_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bills")),
    )
    op.create_index(op.f("ix_bills_user_id"), "bills", ["user_id"])
    for column in (
        sa.Column("bill_id", sa.BigInteger(), nullable=True),
        sa.Column("line_key", sa.String(length=80), nullable=True),
        sa.Column("kind", sa.String(length=10), nullable=True),
        sa.Column("category", sa.String(length=20), nullable=True),
        sa.Column("item", sa.String(length=60), nullable=True),
        sa.Column("order_no", sa.String(length=64), nullable=True),
        sa.Column("shop_order", sa.String(length=64), nullable=True),
        sa.Column("refund_of", sa.String(length=80), nullable=True),
        sa.Column("left_out", sa.String(length=10), nullable=True),
        sa.Column("filled", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    ):
        op.add_column("payment_notices", column)
    op.create_foreign_key(
        op.f("fk_payment_notices_bill_id_bills"),
        "payment_notices",
        "bills",
        ["bill_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.drop_index("uq_payment_notices_user_id_key", "payment_notices")
    op.create_index(
        "uq_payment_notices_user_id_key",
        "payment_notices",
        ["user_id", "key"],
        unique=True,
        postgresql_where=sa.text("bill_id IS NULL"),
    )
    op.create_index(
        "uq_payment_notices_bill_id_key", "payment_notices", ["bill_id", "key"], unique=True
    )
    op.create_index("ix_payment_notices_user_id_key", "payment_notices", ["user_id", "key"])
    op.create_index("ix_payment_notices_user_id_at", "payment_notices", ["user_id", "at"])
    op.add_column(
        "entries",
        sa.Column("chosen", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.alter_column("entries", "chosen", server_default=None)
    op.add_column(
        "entries",
        sa.Column("lines", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "changes", sa.Column("news", sa.Boolean(), nullable=False, server_default=sa.true())
    )
    op.alter_column("changes", "news", server_default=None)


def downgrade() -> None:
    op.drop_column("changes", "news")
    op.drop_column("entries", "lines")
    op.drop_column("entries", "chosen")
    # What only bills tell of goes with them, or taking them in again would count it twice.
    only = """id IN (SELECT entry_id FROM payment_notices WHERE bill_id IS NOT NULL)
        AND id NOT IN (SELECT entry_id FROM payment_notices
                       WHERE bill_id IS NULL AND entry_id IS NOT NULL)"""
    op.execute(f"UPDATE entries SET at = NULL WHERE text IS NOT NULL AND {only}")
    op.execute(f"DELETE FROM entries WHERE text IS NULL AND {only}")
    op.execute("DELETE FROM payment_notices WHERE bill_id IS NOT NULL")
    for index in ("ix_payment_notices_user_id_at", "ix_payment_notices_user_id_key"):
        op.drop_index(index, "payment_notices")
    op.drop_index("uq_payment_notices_user_id_key", "payment_notices")
    op.create_index(
        "uq_payment_notices_user_id_key", "payment_notices", ["user_id", "key"], unique=True
    )
    for column in [
        "filled",
        "left_out",
        "refund_of",
        "shop_order",
        "order_no",
        "item",
        "category",
        "kind",
        "line_key",
        "bill_id",
    ]:
        op.drop_column("payment_notices", column)
    op.drop_table("bills")
