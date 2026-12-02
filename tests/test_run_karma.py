"""Karma awarded through a run (PUT /runs/{id}/karma): same split as the Dossier's Add Karma,
applied as the difference from what the run already gave, all or nothing."""

import asyncio
from contextlib import asynccontextmanager
from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth.dependencies import require_admin_view
from app.db.base import Base
from app.models.adventure_log import AdventureLog
from app.models.character import Character
from app.routers.adventure_logs import set_run_karma
from app.schemas.adventure_log import RunKarmaAwards
from app.services.karma import karma_split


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


async def _run_with(sessions, *runners):
    """Runners as (name, karma_earned, good_karma); returns (run id, {name: character id})."""
    async with sessions() as db:
        chars = [Character(name=n, is_pc=True, karma_earned=e, good_karma=g, karma_pool=1) for n, e, g in runners]
        bystander = Character(name="Not On The Run", is_pc=True)
        log = AdventureLog(title="Silver Angel", session_date=date(2026, 11, 29), objective="o", result="r")
        log.participants = chars  # M2M on the transient object, before add (async rule)
        db.add_all([log, bystander])
        await db.commit()
        return log.id, {c.name: c.id for c in chars + [bystander]}


async def _sheet(sessions, char_id):
    async with sessions() as db:
        c = await db.get(Character, char_id)
        return c.karma_earned, c.good_karma, c.karma_pool


def test_split_sends_every_tenth_point_earned_to_the_pool():
    assert karma_split(6, 4) == (3, 1)    # Night Shift: 6 -> 10
    assert karma_split(0, 5) == (5, 0)
    assert karma_split(9, 1) == (0, 1)
    assert karma_split(10, -1) == (0, -1)  # taking back the 10th point takes back the Pool point


def test_awards_apply_once_and_corrections_move_only_the_difference(tmp_path):
    async def scenario():
        async with _database(tmp_path / "k.db") as sessions:
            run_id, ids = await _run_with(sessions, ("Night Shift", 6, 1), ("Oversight", 0, 0))
            awards = {ids["Night Shift"]: 4, ids["Oversight"]: 5}
            async with sessions() as db:
                log = await set_run_karma(run_id, RunKarmaAwards(awards=awards), db, None)
            assert log.karma_awards == {str(ids["Night Shift"]): 4, str(ids["Oversight"]): 5}
            assert await _sheet(sessions, ids["Night Shift"]) == (10, 4, 2)
            assert await _sheet(sessions, ids["Oversight"]) == (5, 5, 1)

            async with sessions() as db:  # sent again: nothing more is awarded
                await set_run_karma(run_id, RunKarmaAwards(awards=awards), db, None)
            assert await _sheet(sessions, ids["Night Shift"]) == (10, 4, 2)

            async with sessions() as db:  # Oversight corrected 5 -> 6; Night Shift left out keeps hers
                log = await set_run_karma(run_id, RunKarmaAwards(awards={ids["Oversight"]: 6}), db, None)
            assert await _sheet(sessions, ids["Oversight"]) == (6, 6, 1)
            assert log.karma_awards == {str(ids["Night Shift"]): 4, str(ids["Oversight"]): 6}

            async with sessions() as db:  # back to 0 removes the award and the entry
                log = await set_run_karma(run_id, RunKarmaAwards(awards={ids["Night Shift"]: 0}), db, None)
            assert await _sheet(sessions, ids["Night Shift"]) == (6, 1, 1)
            assert str(ids["Night Shift"]) not in log.karma_awards

    asyncio.run(scenario())


def test_runner_not_on_the_run_is_refused(tmp_path):
    async def scenario():
        async with _database(tmp_path / "k.db") as sessions:
            run_id, ids = await _run_with(sessions, ("Leadbelly", 0, 0))
            async with sessions() as db:
                with pytest.raises(HTTPException) as exc:
                    await set_run_karma(run_id, RunKarmaAwards(awards={ids["Not On The Run"]: 3}), db, None)
            assert exc.value.status_code == 422
            assert await _sheet(sessions, ids["Not On The Run"]) == (0, 0, 1)

    asyncio.run(scenario())


def test_all_or_nothing_when_a_correction_hits_spent_karma(tmp_path):
    async def scenario():
        async with _database(tmp_path / "k.db") as sessions:
            run_id, ids = await _run_with(sessions, ("Johnny", 0, 0), ("Lucius", 0, 0))
            async with sessions() as db:
                await set_run_karma(run_id, RunKarmaAwards(awards={ids["Johnny"]: 5, ids["Lucius"]: 5}), db, None)
            async with sessions() as db:  # Lucius spends his Karma on a skill
                lucius = await db.get(Character, ids["Lucius"])
                lucius.good_karma = 0
                await db.commit()
            async with sessions() as db:
                with pytest.raises(HTTPException) as exc:
                    await set_run_karma(
                        run_id, RunKarmaAwards(awards={ids["Johnny"]: 7, ids["Lucius"]: 2}), db, None)
            assert exc.value.status_code == 422
            assert await _sheet(sessions, ids["Johnny"]) == (5, 5, 1)  # Johnny's +2 rolled back too
            async with sessions() as db:
                assert (await db.get(AdventureLog, run_id)).karma_awards == {
                    str(ids["Johnny"]): 5, str(ids["Lucius"]): 5}

    asyncio.run(scenario())


def test_awards_are_bounded():
    with pytest.raises(ValueError):
        RunKarmaAwards(awards={1: -1})
    with pytest.raises(ValueError):
        RunKarmaAwards(awards={1: 101})


def test_admin_in_runner_view_cannot_award():
    with pytest.raises(HTTPException) as exc:
        asyncio.run(require_admin_view("admin-token", {"is_admin": True, "view_as_player": True}))
    assert exc.value.status_code == 403
    asyncio.run(require_admin_view("admin-token", {"is_admin": True, "view_as_player": False}))
