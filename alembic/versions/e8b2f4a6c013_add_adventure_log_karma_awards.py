"""add_adventure_log_karma_awards

The Karma each runner was awarded for a run (PUT /runs/{id}/karma). App startup adds the same
column when it is missing (app/main.py _ensure_adventure_log_karma_awards_column).

Revision ID: e8b2f4a6c013
Revises: d7a1c3e5b902
Create Date: 2026-12-01 00:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e8b2f4a6c013"
down_revision: Union[str, None] = "d7a1c3e5b902"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _columns(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if "karma_awards" not in _columns("adventure_logs"):
        op.add_column(
            "adventure_logs",
            sa.Column("karma_awards", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        )


def downgrade() -> None:
    with op.batch_alter_table("adventure_logs") as batch_op:
        batch_op.drop_column("karma_awards")
