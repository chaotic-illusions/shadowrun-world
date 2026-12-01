"""World State news ticker: GM-written headlines, published-only for players."""

import asyncio
from contextlib import asynccontextmanager

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.base import Base
from app.routers.news import create_news, delete_news, list_news, update_news
from app.schemas.news import MAX_NEWS_ITEMS, NewsItemCreate, NewsItemUpdate

RUNNER = {"is_admin": False, "is_user": True, "user_token": "runner-token", "view_as_player": False}
GM = {"is_admin": True, "is_user": True, "user_token": "admin-token", "view_as_player": False}
GM_AS_RUNNER = {**GM, "view_as_player": True}


@asynccontextmanager
async def _database(path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{path.as_posix()}", connect_args={"timeout": 5})
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    try:
        yield sessions
    finally:
        await engine.dispose()


async def _seed(sessions):
    async with sessions() as db:
        await create_news(NewsItemCreate(outlet="KOMA", headline="Second", sort_order=20), db, "gm")
        await create_news(NewsItemCreate(outlet="KSAF", headline="First", sort_order=10), db, "gm")
        await create_news(NewsItemCreate(outlet="NewsNet", headline="Draft", is_published=False, sort_order=5), db, "gm")


def test_players_see_published_headlines_in_order(tmp_path):
    async def scenario():
        async with _database(tmp_path / "news.db") as sessions:
            await _seed(sessions)
            async with sessions() as db:
                runner = [i.headline for i in await list_news(RUNNER, db)]
                gm = [i.headline for i in await list_news(GM, db)]
                gm_preview = [i.headline for i in await list_news(GM_AS_RUNNER, db)]
            assert runner == ["First", "Second"]
            assert gm == ["Draft", "First", "Second"]
            assert gm_preview == runner

    asyncio.run(scenario())


def test_update_publishes_and_rejects_clearing_required_fields(tmp_path):
    async def scenario():
        async with _database(tmp_path / "news.db") as sessions:
            await _seed(sessions)
            async with sessions() as db:
                draft = (await list_news(GM, db))[0]
                updated = await update_news(draft.id, NewsItemUpdate(is_published=True), db, "gm")
                assert updated.is_published is True
                with pytest.raises(HTTPException) as exc:
                    await update_news(draft.id, NewsItemUpdate(headline=None), db, "gm")
                assert exc.value.status_code == 422
            async with sessions() as db:
                assert len(await list_news(RUNNER, db)) == 3

    asyncio.run(scenario())


def test_delete_removes_the_headline(tmp_path):
    async def scenario():
        async with _database(tmp_path / "news.db") as sessions:
            await _seed(sessions)
            async with sessions() as db:
                first = (await list_news(RUNNER, db))[0]
                await delete_news(first.id, db, "gm")
                assert [i.headline for i in await list_news(GM, db)] == ["Draft", "Second"]
                with pytest.raises(HTTPException) as exc:
                    await delete_news(first.id, db, "gm")
                assert exc.value.status_code == 404

    asyncio.run(scenario())


def test_schema_forbids_unknown_fields_and_blank_headlines():
    with pytest.raises(ValueError):
        NewsItemCreate(outlet="KSAF", headline="")
    with pytest.raises(ValueError):
        NewsItemCreate(outlet="KSAF", headline="x", run_id=1)


def test_ticker_caps_at_max_headlines(tmp_path):
    async def scenario():
        async with _database(tmp_path / "news.db") as sessions:
            async with sessions() as db:
                for i in range(MAX_NEWS_ITEMS):
                    await create_news(NewsItemCreate(outlet="KSAF", headline=f"h{i}"), db, None)
                with pytest.raises(HTTPException) as exc:
                    await create_news(NewsItemCreate(outlet="KSAF", headline="one too many"), db, None)
                assert exc.value.status_code == 409
                assert len(await list_news(GM, db)) == MAX_NEWS_ITEMS

    asyncio.run(scenario())


def test_text_is_trimmed_and_bounds_hold():
    assert NewsItemCreate(outlet="  KSAF ", headline=" Trimmed  ").model_dump()["headline"] == "Trimmed"
    for bad in ({"outlet": "KSAF", "headline": "   "}, {"outlet": "   ", "headline": "x"},
                {"outlet": "KSAF", "headline": "x", "sort_order": 2 ** 63},
                {"outlet": "KSAF", "headline": "x", "sort_order": -1}):
        with pytest.raises(ValueError):
            NewsItemCreate(**bad)
    with pytest.raises(ValueError):
        NewsItemUpdate(headline="  ")


# -- Over HTTP: the real auth dependencies, not direct calls ----------------------------------

def test_only_an_admin_in_admin_view_can_edit_over_http(tmp_path):
    from fastapi import Depends, FastAPI
    from fastapi.testclient import TestClient
    from sqlalchemy.pool import NullPool

    from app.auth.core import hash_token
    from app.auth.dependencies import get_any_token
    from app.auth.rate_limit import _attempts
    from app.dependencies import get_db
    from app.models.auth import UserToken
    from app.routers import news

    # NullPool: no connection outlives the loop that opened it (seeding and TestClient differ).
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'http.db').as_posix()}", poolclass=NullPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def seed():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with sessions() as db:
            db.add_all([UserToken(token_hash=hash_token("gm-secret"), label="GM", is_admin=True),
                        UserToken(token_hash=hash_token("runner-secret"), label="Runner", is_admin=False)])
            await db.commit()
    asyncio.run(seed())

    async def _db():
        async with sessions() as db:
            yield db

    app = FastAPI()
    app.include_router(news.router, prefix="/news", dependencies=[Depends(get_any_token)])
    app.dependency_overrides[get_db] = _db
    gm = {"X-Admin-Token": "gm-secret"}
    gm_as_runner = {**gm, "X-Runner-View": "1"}
    runner = {"X-User-Token": "runner-secret"}
    body = {"outlet": "KSAF", "headline": "Spikes hit Redmond Stuffer Shack"}

    _attempts.clear()
    try:
        with TestClient(app) as client:
            created = client.post("/news/", headers=gm, json=body)
            assert created.status_code == 201
            item = created.json()["id"]
            for headers in (runner, gm_as_runner, {"X-Admin-Token": "wrong"}, {}):
                assert client.post("/news/", headers=headers, json=body).status_code in (401, 403)
                assert client.patch(f"/news/{item}", headers=headers, json={"headline": "x"}).status_code in (401, 403)
                assert client.delete(f"/news/{item}", headers=headers).status_code in (401, 403)
                _attempts.clear()  # failed guesses would otherwise slow the next request
            assert client.patch(f"/news/{item}", headers=gm, json={"is_published": False}).status_code == 200
            assert client.get("/news/", headers=runner).json() == []
            assert client.get("/news/", headers=gm_as_runner).json() == []
            assert [i["id"] for i in client.get("/news/", headers=gm).json()] == [item]
            assert client.delete(f"/news/{item}", headers=gm).status_code == 204
    finally:
        _attempts.clear()
        asyncio.run(engine.dispose())
