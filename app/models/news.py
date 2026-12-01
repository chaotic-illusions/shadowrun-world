from datetime import datetime, UTC
from sqlalchemy import Boolean, Integer, String
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base


class NewsItem(Base):
    """One headline on the World State news ticker.

    Only the GM writes these. Players see published items only, in sort order.
    """

    __tablename__ = "news_items"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    outlet: Mapped[str] = mapped_column(String(60))
    headline: Mapped[str] = mapped_column(String(240))
    is_published: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
