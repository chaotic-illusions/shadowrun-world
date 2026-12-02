from datetime import datetime, UTC
from sqlalchemy import Boolean, Integer, String
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base


class NewsOutlet(Base):
    """A news channel the GM can attribute headlines to (Tools > News).

    Names are unique ignoring case. A headline stores its outlet's name as text; renaming an
    outlet renames it on every headline, and deleting one leaves those headlines with no outlet
    ("") until the GM picks another.
    """

    __tablename__ = "news_outlets"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(60, collation="NOCASE"), unique=True)
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))


class NewsItem(Base):
    """One headline on the World State news ticker.

    Only the GM writes these. Players see published items only, in sort order.
    """

    __tablename__ = "news_items"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    outlet: Mapped[str] = mapped_column(String(60))  # an outlet's name; "" once that outlet is deleted
    headline: Mapped[str] = mapped_column(String(240))
    is_published: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
