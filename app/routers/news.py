from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_admin_token, get_any_token
from app.dependencies import apply_update, get_db, get_or_404
from app.models.news import NewsItem, NewsOutlet
from app.schemas.news import (
    MAX_NEWS_ITEMS, MAX_NEWS_OUTLETS,
    NewsItemCreate, NewsItemRead, NewsItemUpdate, NewsOutletRead, NewsOutletWrite,
)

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


async def _outlet_name(db: AsyncSession, name: str) -> str:
    """The outlet's stored spelling (names match ignoring case), or 422 if it is not in the list."""
    found = await db.scalar(select(NewsOutlet.name).where(NewsOutlet.name == name))
    if found is None:
        raise HTTPException(status_code=422, detail=f"Unknown outlet: {name}. Add it to the outlet list first")
    return found


# -- Outlets ----------------------------------------------------------------------------------
# Declared before the /{item_id} routes; the paths differ in depth anyway, so they never collide.

@router.get("/outlets", response_model=list[NewsOutletRead])
async def list_outlets(
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_gm_editor),
):
    """The GM's outlet list, A-Z, with how many headlines use each."""
    counts = dict((await db.execute(
        select(NewsItem.outlet, func.count()).group_by(NewsItem.outlet)
    )).all())
    outlets = (await db.execute(select(NewsOutlet).order_by(NewsOutlet.name))).scalars().all()
    return [NewsOutletRead(id=o.id, name=o.name, headline_count=counts.get(o.name, 0)) for o in outlets]


@router.post("/outlets", response_model=NewsOutletRead, status_code=201)
async def create_outlet(
    body: NewsOutletWrite,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_gm_editor),
):
    if await db.scalar(select(func.count()).select_from(NewsOutlet)) >= MAX_NEWS_OUTLETS:
        raise HTTPException(status_code=409, detail=f"The outlet list holds at most {MAX_NEWS_OUTLETS}; delete one first")
    outlet = NewsOutlet(name=body.name)
    db.add(outlet)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail=f"An outlet named {body.name} already exists") from exc
    return NewsOutletRead(id=outlet.id, name=outlet.name)


@router.patch("/outlets/{outlet_id}", response_model=NewsOutletRead)
async def rename_outlet(
    outlet_id: int,
    body: NewsOutletWrite,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_gm_editor),
):
    """Rename an outlet and every headline credited to it, in one transaction."""
    outlet = await get_or_404(db, NewsOutlet, outlet_id)
    old = outlet.name
    outlet.name = body.name
    try:
        # The UPDATE autoflushes the rename first, so a duplicate name can fail here, not at commit.
        await db.execute(update(NewsItem).where(NewsItem.outlet == old).values(outlet=body.name))
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail=f"An outlet named {body.name} already exists") from exc
    used = await db.scalar(select(func.count()).select_from(NewsItem).where(NewsItem.outlet == body.name))
    return NewsOutletRead(id=outlet.id, name=body.name, headline_count=used or 0)


@router.delete("/outlets/{outlet_id}", status_code=204)
async def delete_outlet(
    outlet_id: int,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_gm_editor),
):
    """Delete an outlet. Headlines credited to it keep running with no outlet ("") until the GM
    picks another one."""
    outlet = await get_or_404(db, NewsOutlet, outlet_id)
    await db.execute(update(NewsItem).where(NewsItem.outlet == outlet.name).values(outlet=""))
    await db.delete(outlet)
    await db.commit()


# -- Headlines --------------------------------------------------------------------------------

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
    data = body.model_dump()
    data["outlet"] = await _outlet_name(db, body.outlet)
    item = NewsItem(**data)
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
    if body.outlet is not None:
        body.outlet = await _outlet_name(db, body.outlet)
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
