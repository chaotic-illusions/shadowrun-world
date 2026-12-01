"""add_news_items

Headlines for the World State news ticker (app/models/news.py).

Revision ID: c4d9e2f7a611
Revises: b3e7c1d9a420
Create Date: 2026-12-01 00:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c4d9e2f7a611"
down_revision: Union[str, None] = "b3e7c1d9a420"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Startup create_all may already have made it.
    if sa.inspect(op.get_bind()).has_table("news_items"):
        return
    op.create_table(
        "news_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("outlet", sa.String(length=60), nullable=False),
        sa.Column("headline", sa.String(length=240), nullable=False),
        sa.Column("is_published", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_news_items_id", "news_items", ["id"])


def downgrade() -> None:
    op.drop_index("ix_news_items_id", table_name="news_items")
    op.drop_table("news_items")
