"""slipper boxes (bundles) + cart/order bundle columns

Revision ID: a6b7c8d9e0f1
Revises: f4a5b6c7d8e9
Create Date: 2026-12-31 00:00:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a6b7c8d9e0f1"
down_revision: Union[str, None] = "f4a5b6c7d8e9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _ts():
    return [
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    ]


def upgrade() -> None:
    op.create_table(
        "boxes",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("slug", sa.String(255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("image", sa.String(255), nullable=True),
        sa.Column("status", sa.SmallInteger(), nullable=False, server_default="1"),
        sa.Column("price", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sale_price", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("date_on_sale_from", sa.DateTime(), nullable=True),
        sa.Column("date_on_sale_to", sa.DateTime(), nullable=True),
        *_ts(),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("slug", name="uq_boxes_slug"),
    )
    op.create_table(
        "box_items",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("box_id", sa.Integer(), sa.ForeignKey("boxes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id", ondelete="CASCADE"), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        *_ts(),
    )

    # cart_items: bundle_key توی یکتایی می‌آد. اول یکتایی جدید ساخته می‌شه و بعد
    # قدیمی حذف (MySQL نمی‌ذاره ایندکسی که کلید خارجی cart_id بهش تکیه داره اول حذف بشه)
    op.add_column("cart_items", sa.Column("bundle_key", sa.String(36), nullable=False, server_default=""))
    op.add_column("cart_items", sa.Column("box_id", sa.Integer(), nullable=True))
    op.create_foreign_key("fk_cart_items_box", "cart_items", "boxes", ["box_id"], ["id"], ondelete="SET NULL")
    op.create_unique_constraint(
        "uq_cart_item_variant_bundle", "cart_items",
        ["cart_id", "product_id", "product_color_id", "product_size_id", "bundle_key"],
    )
    op.drop_constraint("uq_cart_item_variant", "cart_items", type_="unique")

    op.add_column("order_items", sa.Column("box_id", sa.Integer(), nullable=True))
    op.add_column("order_items", sa.Column("box_name", sa.String(255), nullable=True))
    op.add_column("order_items", sa.Column("bundle_key", sa.String(36), nullable=True))
    op.create_foreign_key("fk_order_items_box", "order_items", "boxes", ["box_id"], ["id"], ondelete="SET NULL")


def downgrade() -> None:
    op.drop_constraint("fk_order_items_box", "order_items", type_="foreignkey")
    op.drop_column("order_items", "bundle_key")
    op.drop_column("order_items", "box_name")
    op.drop_column("order_items", "box_id")

    op.execute("DELETE FROM cart_items WHERE bundle_key <> ''")
    op.create_unique_constraint(
        "uq_cart_item_variant", "cart_items",
        ["cart_id", "product_id", "product_color_id", "product_size_id"],
    )
    op.drop_constraint("uq_cart_item_variant_bundle", "cart_items", type_="unique")
    op.drop_constraint("fk_cart_items_box", "cart_items", type_="foreignkey")
    op.drop_column("cart_items", "box_id")
    op.drop_column("cart_items", "bundle_key")

    op.drop_table("box_items")
    op.drop_table("boxes")
