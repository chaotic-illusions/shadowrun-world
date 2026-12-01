from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_admin_token, get_any_token
from app.dependencies import apply_update, get_db, get_or_404
from app.models.news import NewsItem
from app.schemas.news import MAX_NEWS_ITEMS, NewsItemCreate, NewsItemRead, NewsItemUpdate

router = APIRouter()


def _gm_view(auth: dict) -> bool:
    return bool(auth.get("is_admin")) and not auth.get("view_as_player")


async def require_gm_editor(
    _: str = Depends(get_admin_token),
    auth: dict = Depends(get_any_token),
) -> None:
    """Writes need a valid admin token AND admin view: a GM previewing as a runner is a runner here."""
    if not _gm_view(auth):
        raise HTTPException(status_code=403, detail="Switch to admin view to edit headlines")


@router.get("/", response_model=list[NewsItemRead])
async def list_news(
    auth: dict = Depends(get_any_token),
    db: AsyncSession = Depends(get_db),
):
    """Ticker headlines in display order. Players (and the GM in runner view) get published ones only."""
    q = select(NewsItem).order_by(NewsItem.sort_order, NewsItem.id)
    if not _gm_view(auth):
        q = q.where(NewsItem.is_published == True)  # noqa: E712
    return (await db.execute(q)).scalars().all()


@router.post("/", response_model=NewsItemRead, status_code=201)
async def create_news(
    body: NewsItemCreate,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_gm_editor),
):
    if await db.scalar(select(func.count()).select_from(NewsItem)) >= MAX_NEWS_ITEMS:
        raise HTTPException(
            status_code=409,
            detail=f"The ticker holds at most {MAX_NEWS_ITEMS} headlines; delete one first",
        )
    item = NewsItem(**body.model_dump())
    db.add(item)
    await db.commit()
    await db.refresh(item)
    return item


@router.patch("/{item_id}", response_model=NewsItemRead)
async def update_news(
    item_id: int,
    body: NewsItemUpdate,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_gm_editor),
):
    item = await get_or_404(db, NewsItem, item_id)
    nulled = [f for f in ("outlet", "headline", "is_published", "sort_order")
              if f in body.model_fields_set and getattr(body, f) is None]
    if nulled:
        raise HTTPException(status_code=422, detail=f"Cannot clear: {', '.join(nulled)}")
    await apply_update(db, item, body)
    return item


@router.delete("/{item_id}", status_code=204)
async def delete_news(
    item_id: int,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_gm_editor),
):
    item = await get_or_404(db, NewsItem, item_id)
    await db.delete(item)
    await db.commit()
