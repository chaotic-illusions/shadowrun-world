"""Real names (characters.first_name/last_name/real_name_known) apart from the alias in `name`.

Hidden: only the GM, the runner's player and a contact's owning player read the real name.
Known: everyone does, and every page shows "First 'Alias' Last" (display_name). Players and
the GM both control the reveal. Calls the real router functions against a throwaway DB, same
pattern as tests/test_contact_ownership.py.
"""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth.core import hash_token
from app.db.base import Base
from app.models.character import Character, format_display_name
from app.models.contact import Contact
from app.routers.characters import get_character, get_character_contacts, list_characters, update_character
from app.routers.contacts import list_contacts
from app.schemas.character import CharacterUpdate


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


def _ctx(token, admin=False):
    return {"is_admin": admin, "is_user": not admin, "user_token": token, "view_as_player": False}


GRISTLE_PLAYER, OTHER, ADMIN = _ctx("gristle-token"), _ctx("other-token"), _ctx(None, admin=True)


async def _seed(db):
    """Gristle (Tobias Marrow) made Tripwire (Wendy Okafor) at chargen; Ironside is
    another player's runner."""
    gristle = Character(name="Gristle", is_pc=True, first_name="Tobias", last_name="Marrow",
                       owner_token=hash_token("gristle-token"))
    ironside = Character(name="Ironside", is_pc=True, owner_token=hash_token("other-token"))
    db.add_all([gristle, ironside])
    await db.flush()
    tripwire = Character(name="Tripwire", is_pc=False, first_name="Wendy", last_name="Okafor",
                          origin_pc_id=gristle.id)
    db.add(tripwire)
    await db.flush()
    db.add(Contact(owner_id=gristle.id, npc_id=tripwire.id, name="Tripwire", contact_type="Contact", loyalty=1))
    await db.commit()
    return SimpleNamespace(gristle=gristle.id, ironside=ironside.id, tripwire=tripwire.id)


def _run(tmp_path, name, scenario):
    async def go():
        async with _database(tmp_path / f"{name}.db") as sessions:
            async with sessions() as db:
                ids = await _seed(db)
            async with sessions() as db:
                await scenario(db, ids)
    asyncio.run(go())


@pytest.mark.parametrize("first,last,known,expected", [
    ("Tobias", "Marrow", True, "Tobias 'Gristle' Marrow"),
    ("Tobias", "Marrow", False, "Gristle"),
    ("Det. Amos", "Pruitt", True, "Det. Amos 'Gristle' Pruitt"),
    ("Bruno", None, True, "Bruno 'Gristle'"),
    (None, None, True, "Gristle"),          # known but nothing to show: just the alias
    ("  ", "", True, "Gristle"),
])
def test_display_name(first, last, known, expected):
    assert format_display_name("Gristle", first, last, known) == expected


def test_hidden_real_name_reaches_only_gm_and_owners(tmp_path):
    async def scenario(db, ids):
        for cid, real in ((ids.gristle, ("Tobias", "Marrow")), (ids.tripwire, ("Wendy", "Okafor"))):
            for ctx in (ADMIN, GRISTLE_PLAYER):
                got = await get_character(cid, ctx=ctx, db=db)
                assert (got["first_name"], got["last_name"]) == real
            other = await get_character(cid, ctx=OTHER, db=db)
            assert (other["first_name"], other["last_name"]) == (None, None)
            listed = {c["id"]: c for c in await list_characters(None, None, None, ctx=OTHER, db=db)}[cid]
            assert (listed["first_name"], listed["last_name"]) == (None, None)
        # Everyone, the owner included, sees the alias as the display name while it's hidden.
        assert (await get_character(ids.gristle, ctx=GRISTLE_PLAYER, db=db))["display_name"] == "Gristle"
        assert (await get_character(ids.gristle, ctx=OTHER, db=db))["display_name"] == "Gristle"
    _run(tmp_path, "hidden", scenario)


def test_owner_reveals_their_runner_and_their_contact(tmp_path):
    async def scenario(db, ids):
        await update_character(ids.gristle, CharacterUpdate(real_name_known=True), db, GRISTLE_PLAYER)
        await update_character(ids.tripwire, CharacterUpdate(real_name_known=True), db, GRISTLE_PLAYER)
        runner = await get_character(ids.gristle, ctx=OTHER, db=db)
        assert (runner["first_name"], runner["display_name"]) == ("Tobias", "Tobias 'Gristle' Marrow")
        contact = await get_character(ids.tripwire, ctx=OTHER, db=db)
        assert contact["display_name"] == "Wendy 'Tripwire' Okafor"
        # Contact rows carry their NPC's display name, on both contact routes.
        rows = await list_contacts(owner_id=ids.gristle, organization_id=None, ctx=OTHER, db=db)
        assert [c["display_name"] for c in rows] == ["Wendy 'Tripwire' Okafor"]
        assert rows[0]["name"] == "Tripwire"
        rows = await get_character_contacts(ids.gristle, db=db, ctx=OTHER)
        assert [c["display_name"] for c in rows] == ["Wendy 'Tripwire' Okafor"]
        # And hiding it again takes it back from everyone else.
        await update_character(ids.gristle, CharacterUpdate(real_name_known=False), db, GRISTLE_PLAYER)
        assert (await get_character(ids.gristle, ctx=OTHER, db=db))["first_name"] is None
    _run(tmp_path, "reveal", scenario)


def test_owner_edits_the_real_name(tmp_path):
    async def scenario(db, ids):
        got = await update_character(ids.gristle, CharacterUpdate(first_name="Tobin"), db, GRISTLE_PLAYER)
        assert got["first_name"] == "Tobin"
        got = await update_character(ids.tripwire, CharacterUpdate(last_name="Okafor-Pike"), db, GRISTLE_PLAYER)
        assert got["last_name"] == "Okafor-Pike"
    _run(tmp_path, "edit", scenario)


@pytest.mark.parametrize("field,value", [("real_name_known", True), ("first_name", "Mine")])
def test_other_players_cannot_reveal_or_rename(tmp_path, field, value):
    async def scenario(db, ids):
        for cid in (ids.gristle, ids.tripwire):
            with pytest.raises(HTTPException) as exc:
                await update_character(cid, CharacterUpdate(**{field: value}), db, OTHER)
            assert exc.value.status_code == 403
    _run(tmp_path, f"other_{field}", scenario)


def test_gm_reveals_any_name(tmp_path):
    async def scenario(db, ids):
        await update_character(ids.tripwire, CharacterUpdate(real_name_known=True), db, ADMIN)
        assert (await get_character(ids.tripwire, ctx=OTHER, db=db))["last_name"] == "Okafor"
    _run(tmp_path, "gm", scenario)


def test_real_name_known_cannot_be_nulled():
    # An explicit null used to reach the NOT NULL column and fail as a 500.
    with pytest.raises(ValueError):
        CharacterUpdate(real_name_known=None)
    assert CharacterUpdate(first_name=None).model_dump(exclude_unset=True) == {"first_name": None}
    assert CharacterUpdate(name="x").model_dump(exclude_unset=True) == {"name": "x"}
