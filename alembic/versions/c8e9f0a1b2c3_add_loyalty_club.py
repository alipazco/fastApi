"""loyalty club: personal coupons

Revision ID: c8e9f0a1b2c3
Revises: b7d8e9f0a1b2
Create Date: 2027-01-01 00:00:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c8e9f0a1b2c3"
down_revision: Union[str, None] = "b7d8e9f0a1b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("coupons", sa.Column("user_id", sa.Integer(), nullable=True))
    op.add_column("coupons", sa.Column("source", sa.String(16), nullable=False, server_default="manual"))
    op.create_index("ix_coupons_user_id", "coupons", ["user_id"])
    op.create_foreign_key("fk_coupons_user_id", "coupons", "users", ["user_id"], ["id"], ondelete="CASCADE")


def downgrade() -> None:
    op.drop_constraint("fk_coupons_user_id", "coupons", type_="foreignkey")
    op.drop_index("ix_coupons_user_id", table_name="coupons")
    op.drop_column("coupons", "source")
    op.drop_column("coupons", "user_id")
