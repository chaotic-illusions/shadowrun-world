"""add_org_standing_known

org_standings.known: False hides a standing from the runner (and every player view) until the GM
reveals it -- a Johnson's real backer, a corp that has the runners' faces. It still counts like any
other standing. Existing standings start known. App startup adds the same column when it is missing
(app/main.py _ensure_org_standing_known_column).

Revision ID: a6c3e9f2d817
Revises: b7e4c9a2d518
Create Date: 2026-12-15 00:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a6c3e9f2d817"
down_revision: Union[str, None] = "b7e4c9a2d518"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    if "known" not in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("org_standings")}:
        op.add_column("org_standings",
                      sa.Column("known", sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade() -> None:
    with op.batch_alter_table("org_standings") as batch_op:
        batch_op.drop_column("known")
