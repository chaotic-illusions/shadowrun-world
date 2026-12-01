from datetime import datetime
from typing import Annotated, Optional
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

# The ticker shows at most this many headlines; create_news refuses more.
MAX_NEWS_ITEMS = 20

# Trimmed before the length check, so "   " is rejected rather than stored as a blank headline.
Outlet = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
Headline = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]
SortOrder = Annotated[int, Field(ge=0, le=100_000)]


class NewsItemCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outlet: Outlet
    headline: Headline
    is_published: bool = True
    sort_order: SortOrder = 0


class NewsItemUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outlet: Optional[Outlet] = None
    headline: Optional[Headline] = None
    is_published: Optional[bool] = None
    sort_order: Optional[SortOrder] = None


class NewsItemRead(BaseModel):
    id: int
    outlet: str
    headline: str
    is_published: bool
    sort_order: int
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)
