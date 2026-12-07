"""add_character_attribute_losses

Permanent attribute losses the GM records (SR2 p.113, Deadly Wounds and Permanent Damage). Each
loss lowers the attribute and its racial maximum by 1. App startup adds the same column when it is
missing (app/main.py _ensure_character_attribute_losses_column).

Revision ID: b7e4c9a2d518
Revises: c4d8e2f6a913
Create Date: 2026-12-06 00:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b7e4c9a2d518"
down_revision: Union[str, None] = "c4d8e2f6a913"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _columns(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if "attribute_losses" not in _columns("characters"):
        op.add_column(
            "characters",
            sa.Column("attribute_losses", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        )


def downgrade() -> None:
    with op.batch_alter_table("characters") as batch_op:
        batch_op.drop_column("attribute_losses")
