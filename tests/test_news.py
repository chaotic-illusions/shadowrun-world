"""World State news ticker: GM-written headlines, published-only for players."""

import asyncio
from contextlib import asynccontextmanager

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.base import Base
from app.models.news import NewsOutlet
from app.routers.news import (
    create_news, create_outlet, delete_news, delete_outlet, list_news, list_outlets, rename_outlet, update_news,
)
from app.schemas.news import MAX_NEWS_ITEMS, MAX_NEWS_OUTLETS, NewsItemCreate, NewsItemUpdate, NewsOutletWrite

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


async def _outlets(sessions, *names):
    async with sessions() as db:
        db.add_all([NewsOutlet(name=n) for n in names])
        await db.commit()


async def _seed(sessions):
    await _outlets(sessions, "KSAF", "KOMA", "NewsNet")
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
            await _outlets(sessions, "KSAF")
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
            db.add(NewsOutlet(name="KSAF"))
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
                for method, path, payload in (("POST", "/news/", body),
                                              ("PATCH", f"/news/{item}", {"headline": "x"}),
                                              ("DELETE", f"/news/{item}", None),
                                              ("GET", "/news/outlets", None),
                                              ("POST", "/news/outlets", {"name": "Z"}),
                                              ("PATCH", "/news/outlets/1", {"name": "Z"}),
                                              ("DELETE", "/news/outlets/1", None)):
                    status = client.request(method, path, headers=headers, json=payload).status_code
                    assert status in (401, 403), (method, path, headers, status)
                    _attempts.clear()  # failed guesses would otherwise trip the backoff (429)
            assert client.patch(f"/news/{item}", headers=gm, json={"is_published": False}).status_code == 200
            assert client.get("/news/", headers=runner).json() == []
            assert client.get("/news/", headers=gm_as_runner).json() == []
            assert [i["id"] for i in client.get("/news/", headers=gm).json()] == [item]
            assert client.delete(f"/news/{item}", headers=gm).status_code == 204
    finally:
        _attempts.clear()
        asyncio.run(engine.dispose())


# -- Outlets ----------------------------------------------------------------------------------

def test_headlines_must_name_a_listed_outlet_in_its_stored_spelling(tmp_path):
    async def scenario():
        async with _database(tmp_path / "news.db") as sessions:
            await _outlets(sessions, "KSAF")
            async with sessions() as db:
                with pytest.raises(HTTPException) as exc:
                    await create_news(NewsItemCreate(outlet="Nobody News", headline="x"), db, None)
                assert exc.value.status_code == 422
                item = await create_news(NewsItemCreate(outlet="ksaf", headline="x"), db, None)
                assert item.outlet == "KSAF"
                with pytest.raises(HTTPException):
                    await update_news(item.id, NewsItemUpdate(outlet="Nobody News"), db, None)

    asyncio.run(scenario())


def test_outlet_rename_follows_headlines_and_delete_clears_them(tmp_path):
    async def scenario():
        async with _database(tmp_path / "news.db") as sessions:
            await _seed(sessions)  # KSAF, KOMA, NewsNet; KSAF and KOMA credited, NewsNet on the draft
            async with sessions() as db:
                outlets = {o.name: o for o in await list_outlets(db, None)}
                assert outlets["KSAF"].headline_count == 1
                renamed = await rename_outlet(outlets["KSAF"].id, NewsOutletWrite(name=" KSAF-TV "), db, None)
                assert renamed.name == "KSAF-TV" and renamed.headline_count == 1
                assert "KSAF-TV" in [i.outlet for i in await list_news(GM, db)]

                with pytest.raises(HTTPException) as exc:  # duplicate, ignoring case
                    await rename_outlet(outlets["KOMA"].id, NewsOutletWrite(name="ksaf-tv"), db, None)
                assert exc.value.status_code == 409
            async with sessions() as db:
                assert "KOMA" in [i.outlet for i in await list_news(GM, db)]  # rolled back
                with pytest.raises(HTTPException) as exc:
                    await create_outlet(NewsOutletWrite(name="koma"), db, None)
                assert exc.value.status_code == 409

                # Deleting an outlet in use leaves its headline running with no outlet.
                await delete_outlet(outlets["KOMA"].id, db, None)
                by_headline = {i.headline: i.outlet for i in await list_news(GM, db)}
                assert by_headline["Second"] == "" and by_headline["First"] == "KSAF-TV"
                assert "KOMA" not in [o.name for o in await list_outlets(db, None)]
                # ...until the GM picks another one; a blank outlet can't be set on purpose.
                second = next(i for i in await list_news(GM, db) if i.headline == "Second")
                assert (await update_news(second.id, NewsItemUpdate(outlet="NewsNet"), db, None)).outlet == "NewsNet"
                with pytest.raises(ValueError):
                    NewsItemUpdate(outlet="")
                extra = await create_outlet(NewsOutletWrite(name="Rat City Radio"), db, None)
                await delete_outlet(extra.id, db, None)
                assert "Rat City Radio" not in [o.name for o in await list_outlets(db, None)]

    asyncio.run(scenario())


def test_outlet_list_is_capped(tmp_path):
    async def scenario():
        async with _database(tmp_path / "news.db") as sessions:
            await _outlets(sessions, *[f"Outlet {i}" for i in range(MAX_NEWS_OUTLETS)])
            async with sessions() as db:
                with pytest.raises(HTTPException) as exc:
                    await create_outlet(NewsOutletWrite(name="One too many"), db, None)
                assert exc.value.status_code == 409

    asyncio.run(scenario())


def test_startup_fills_a_new_outlet_table_once(tmp_path, monkeypatch):
    import app.main as main
    from app.data.news_outlets import DEFAULT_NEWS_OUTLETS
    from app.models.news import NewsItem

    async def scenario():
        engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'boot.db').as_posix()}")
        monkeypatch.setattr(main, "engine", engine)
        monkeypatch.setattr(main, "async_session", async_sessionmaker(engine, expire_on_commit=False))
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with main.async_session() as db:  # a headline from before the outlet list
                db.add_all([NewsItem(outlet="Seattle Screamsheet", headline="old"),
                            NewsItem(outlet="ksaf", headline="older"),
                            NewsItem(outlet="", headline="outlet deleted")])
                await db.commit()
            await main._seed_news_outlets()
            async with main.async_session() as db:
                names = [o.name for o in await list_outlets(db, None)]
                assert len(names) == len(DEFAULT_NEWS_OUTLETS) + 1 and "Seattle Screamsheet" in names
                assert "ksaf" not in names
                assert "" not in names
                assert sorted(i.outlet for i in await list_news(GM, db)) == ["", "KSAF", "Seattle Screamsheet"]
                for o in await list_outlets(db, None):
                    if o.headline_count == 0:
                        await delete_outlet(o.id, db, None)
            await main._seed_news_outlets()  # the GM's deletions stick
            async with main.async_session() as db:
                assert len(await list_outlets(db, None)) == 2
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_migration_lists_outlets_that_existing_headlines_use(tmp_path):
    import sqlite3
    from tests.test_alembic_migrations import _alembic

    database = tmp_path / "upgrade.db"
    _alembic(database, "upgrade", "c4d9e2f7a611")  # headlines, but no outlet list yet
    with sqlite3.connect(database) as db:
        db.execute("INSERT INTO news_items (outlet, headline, is_published, sort_order, created_at) "
                   "VALUES ('koma', 'x', 1, 10, '2026-12-01'), ('Seattle Screamsheet', 'y', 1, 20, '2026-12-01')")
    _alembic(database, "upgrade", "d7a1c3e5b902")
    with sqlite3.connect(database) as db:
        names = {row[0] for row in db.execute("SELECT name FROM news_outlets")}
        credited = sorted(row[0] for row in db.execute("SELECT outlet FROM news_items"))
    assert {"KSAF", "KOMA", "Seattle Screamsheet"} <= names and "koma" not in names
    assert credited == ["KOMA", "Seattle Screamsheet"]
