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


SETTER_PLAYER, OTHER, ADMIN = _ctx("setter-token"), _ctx("other-token"), _ctx(None, admin=True)


async def _seed(db):
    """Setter (Bigsby Fletcher) made Minefield (Margaret Dunleavy) at chargen; Leadbelly is
    another player's runner."""
    setter = Character(name="Setter", is_pc=True, first_name="Bigsby", last_name="Fletcher",
                       owner_token=hash_token("setter-token"))
    leadbelly = Character(name="Leadbelly", is_pc=True, owner_token=hash_token("other-token"))
    db.add_all([setter, leadbelly])
    await db.flush()
    minefield = Character(name="Minefield", is_pc=False, first_name="Margaret", last_name="Dunleavy",
                          origin_pc_id=setter.id)
    db.add(minefield)
    await db.flush()
    db.add(Contact(owner_id=setter.id, npc_id=minefield.id, name="Minefield", contact_type="Contact", loyalty=1))
    await db.commit()
    return SimpleNamespace(setter=setter.id, leadbelly=leadbelly.id, minefield=minefield.id)


def _run(tmp_path, name, scenario):
    async def go():
        async with _database(tmp_path / f"{name}.db") as sessions:
            async with sessions() as db:
                ids = await _seed(db)
            async with sessions() as db:
                await scenario(db, ids)
    asyncio.run(go())


@pytest.mark.parametrize("first,last,known,expected", [
    ("Bigsby", "Fletcher", True, "Bigsby 'Setter' Fletcher"),
    ("Bigsby", "Fletcher", False, "Setter"),
    ("Det. Hollis", "Grady", True, "Det. Hollis 'Setter' Grady"),
    ("Bruno", None, True, "Bruno 'Setter'"),
    (None, None, True, "Setter"),          # known but nothing to show: just the alias
    ("  ", "", True, "Setter"),
])
def test_display_name(first, last, known, expected):
    assert format_display_name("Setter", first, last, known) == expected


def test_hidden_real_name_reaches_only_gm_and_owners(tmp_path):
    async def scenario(db, ids):
        for cid, real in ((ids.setter, ("Bigsby", "Fletcher")), (ids.minefield, ("Margaret", "Dunleavy"))):
            for ctx in (ADMIN, SETTER_PLAYER):
                got = await get_character(cid, ctx=ctx, db=db)
                assert (got["first_name"], got["last_name"]) == real
            other = await get_character(cid, ctx=OTHER, db=db)
            assert (other["first_name"], other["last_name"]) == (None, None)
            listed = {c["id"]: c for c in await list_characters(None, None, None, ctx=OTHER, db=db)}[cid]
            assert (listed["first_name"], listed["last_name"]) == (None, None)
        # Everyone, the owner included, sees the alias as the display name while it's hidden.
        assert (await get_character(ids.setter, ctx=SETTER_PLAYER, db=db))["display_name"] == "Setter"
        assert (await get_character(ids.setter, ctx=OTHER, db=db))["display_name"] == "Setter"
    _run(tmp_path, "hidden", scenario)


def test_owner_reveals_their_runner_and_their_contact(tmp_path):
    async def scenario(db, ids):
        await update_character(ids.setter, CharacterUpdate(real_name_known=True), db, SETTER_PLAYER)
        await update_character(ids.minefield, CharacterUpdate(real_name_known=True), db, SETTER_PLAYER)
        runner = await get_character(ids.setter, ctx=OTHER, db=db)
        assert (runner["first_name"], runner["display_name"]) == ("Bigsby", "Bigsby 'Setter' Fletcher")
        contact = await get_character(ids.minefield, ctx=OTHER, db=db)
        assert contact["display_name"] == "Margaret 'Minefield' Dunleavy"
        # Contact rows carry their NPC's display name, on both contact routes.
        rows = await list_contacts(owner_id=ids.setter, organization_id=None, ctx=OTHER, db=db)
        assert [c["display_name"] for c in rows] == ["Margaret 'Minefield' Dunleavy"]
        assert rows[0]["name"] == "Minefield"
        rows = await get_character_contacts(ids.setter, db=db, ctx=OTHER)
        assert [c["display_name"] for c in rows] == ["Margaret 'Minefield' Dunleavy"]
        # And hiding it again takes it back from everyone else.
        await update_character(ids.setter, CharacterUpdate(real_name_known=False), db, SETTER_PLAYER)
        assert (await get_character(ids.setter, ctx=OTHER, db=db))["first_name"] is None
    _run(tmp_path, "reveal", scenario)


def test_owner_edits_the_real_name(tmp_path):
    async def scenario(db, ids):
        got = await update_character(ids.setter, CharacterUpdate(first_name="Bixby"), db, SETTER_PLAYER)
        assert got["first_name"] == "Bixby"
        got = await update_character(ids.minefield, CharacterUpdate(last_name="Dunleavy-Pike"), db, SETTER_PLAYER)
        assert got["last_name"] == "Dunleavy-Pike"
    _run(tmp_path, "edit", scenario)


@pytest.mark.parametrize("field,value", [("real_name_known", True), ("first_name", "Mine")])
def test_other_players_cannot_reveal_or_rename(tmp_path, field, value):
    async def scenario(db, ids):
        for cid in (ids.setter, ids.minefield):
            with pytest.raises(HTTPException) as exc:
                await update_character(cid, CharacterUpdate(**{field: value}), db, OTHER)
            assert exc.value.status_code == 403
    _run(tmp_path, f"other_{field}", scenario)


def test_gm_reveals_any_name(tmp_path):
    async def scenario(db, ids):
        await update_character(ids.minefield, CharacterUpdate(real_name_known=True), db, ADMIN)
        assert (await get_character(ids.minefield, ctx=OTHER, db=db))["last_name"] == "Dunleavy"
    _run(tmp_path, "gm", scenario)


def test_real_name_known_cannot_be_nulled():
    # An explicit null used to reach the NOT NULL column and fail as a 500.
    with pytest.raises(ValueError):
        CharacterUpdate(real_name_known=None)
    assert CharacterUpdate(first_name=None).model_dump(exclude_unset=True) == {"first_name": None}
    assert CharacterUpdate(name="x").model_dump(exclude_unset=True) == {"name": "x"}
