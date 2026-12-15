"""Hidden org standings (org_standings.known = False): applied and counted like any other, shown to
the GM, kept out of every player read until revealed.

Direct router-call style against a throwaway aiosqlite DB, as in test_org_affiliation_weighting.py.
"""
import asyncio
from contextlib import asynccontextmanager

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.base import Base
from app.models.campaign import CampaignState
from app.models.character import Character
from app.models.organization import Organization
from app.models.reputation import OrgStanding
from app.routers.adventure_logs import ApplyChangesRequest, apply_world_changes, party_stats
from app.routers.reputation import list_org_standings, update_org_standing
from app.schemas.reputation import OrgStandingUpdate

GM = {"is_admin": True}
PLAYER = {"is_admin": False}
GM_AS_PLAYER = {"is_admin": True, "view_as_player": True}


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


def _change(pc_id, org_id, delta, hidden=None):
    item = {"type": "org_standing", "character_id": pc_id, "delta": delta, "org_id": org_id}
    if hidden is not None:
        item["hidden"] = hidden
    return ApplyChangesRequest(changes=[item])


async def _orgs_seen(sessions, ctx, pc_id):
    async with sessions() as db:
        rows = await list_org_standings(character_id=pc_id, organization_id=None, ctx=ctx, db=db)
    return {r["organization_id"]: r["standing"] for r in rows}


async def _party_orgs(sessions, ctx, pc_id):
    async with sessions() as db:
        stats = await party_stats(auth=ctx, db=db)
    return {s["org_id"]: (s["standing"], s["known"]) for s in stats["char_rep"][pc_id]["standings"]}


def test_hidden_standing_is_gm_only_until_revealed(tmp_path):
    async def scenario():
        async with _database(tmp_path / "hidden.db") as sessions:
            async with sessions() as db:
                pc = Character(name="Runner", is_pc=True, is_active=True)
                ares = Organization(name="Ares", org_type="megacorp", is_active=True)
                knight = Organization(name="Knight Errant", org_type="security", is_active=True)
                db.add_all([pc, ares, knight, CampaignState(id=1, current_tick=0)])
                await db.commit()
                pc_id, ares_id, ke_id = pc.id, ares.id, knight.id

            async with sessions() as db:
                res = await apply_world_changes(_change(pc_id, ares_id, 2, hidden=True), db=db, _="admin")
                assert res["applied"][0]["desc"].endswith("(hidden)")
                await apply_world_changes(_change(pc_id, ke_id, 1), db=db, _="admin")

            # The GM sees both; players, and the GM previewing as a player, see only the known one.
            assert await _orgs_seen(sessions, GM, pc_id) == {ares_id: 2, ke_id: 1}
            assert await _orgs_seen(sessions, PLAYER, pc_id) == {ke_id: 1}
            assert await _orgs_seen(sessions, GM_AS_PLAYER, pc_id) == {ke_id: 1}
            assert await _party_orgs(sessions, GM, pc_id) == {ares_id: (2, False), ke_id: (1, True)}
            assert await _party_orgs(sessions, PLAYER, pc_id) == {ke_id: (1, True)}

            # A later change with no hidden flag leaves it hidden, and still counts.
            async with sessions() as db:
                await apply_world_changes(_change(pc_id, ares_id, 1), db=db, _="admin")
            assert await _orgs_seen(sessions, PLAYER, pc_id) == {ke_id: 1}
            assert (await _orgs_seen(sessions, GM, pc_id))[ares_id] == 3

            # The GM reveals it.
            async with sessions() as db:
                sid = await db.scalar(select(OrgStanding.id).where(OrgStanding.organization_id == ares_id))
                await update_org_standing(standing_id=sid, body=OrgStandingUpdate(known=True), db=db, _="admin")
            assert await _orgs_seen(sessions, PLAYER, pc_id) == {ares_id: 3, ke_id: 1}

            # hidden=True on a known standing hides it again (the GM's call).
            async with sessions() as db:
                await apply_world_changes(_change(pc_id, ke_id, -1, hidden=True), db=db, _="admin")
            assert await _orgs_seen(sessions, PLAYER, pc_id) == {ares_id: 3}

    asyncio.run(scenario())
