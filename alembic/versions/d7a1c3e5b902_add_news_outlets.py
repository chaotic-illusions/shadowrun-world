"""add_news_outlets

The GM's list of news outlets for the World State ticker (app/models/news.py NewsOutlet), filled
with the starter outlets plus any outlet a headline already credits. App startup does the same
when it is the one creating the table (app/main.py _seed_news_outlets).

Revision ID: d7a1c3e5b902
Revises: c4d9e2f7a611
Create Date: 2026-12-01 00:00:00.000000
"""
from datetime import datetime, UTC
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d7a1c3e5b902"
down_revision: Union[str, None] = "c4d9e2f7a611"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Frozen copy of app/data/news_outlets.py DEFAULT_NEWS_OUTLETS at the time of this migration.
_STARTER_OUTLETS = [
    "KSAF", "KOMA", "NewsNet", "Metroplex Dispatch", "Lone Star PIO", "Barrens Bulletin",
    "Corp Ledger", "Puget Sound Screamsheet", "UCAS Federal Wire", "Salish-Shidhe Free Press",
    "Pacific Rim Business Daily", "Rat City Radio",
]


def upgrade() -> None:
    bind = op.get_bind()
    # Startup create_all may already have made (and filled) it.
    if sa.inspect(bind).has_table("news_outlets"):
        return
    outlets = op.create_table(
        "news_outlets",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=60, collation="NOCASE"), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_news_outlets_id", "news_outlets", ["id"])

    in_use = [row[0] for row in bind.execute(sa.text("SELECT DISTINCT outlet FROM news_items")) if row[0]]
    names: dict[str, str] = {}
    for name in [*_STARTER_OUTLETS, *in_use]:
        names.setdefault(name.casefold(), name)
    now = datetime.now(UTC).replace(tzinfo=None)
    op.bulk_insert(outlets, [{"name": name, "created_at": now} for name in names.values()])
    for name in in_use:
        if names[name.casefold()] != name:
            bind.execute(sa.text("UPDATE news_items SET outlet = :new WHERE outlet = :old"),
                         {"new": names[name.casefold()], "old": name})


def downgrade() -> None:
    op.drop_index("ix_news_outlets_id", table_name="news_outlets")
    op.drop_table("news_outlets")
