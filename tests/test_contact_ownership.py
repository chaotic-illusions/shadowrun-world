"""Players edit the contact NPCs their runners made at chargen (Character.origin_pc_id).

Calls the real router functions against a throwaway DB, same pattern as
tests/test_character_permissions.py.
"""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth.core import hash_token
from app.db.base import Base
from app.models.character import Character
from app.models.contact import Contact
from app.models.organization import Organization
from app.routers.contacts import create_contact, update_contact
from app.routers.characters import (
    _create_dossier_contacts,
    delete_character,
    get_character,
    list_characters,
    my_character_ids,
    update_character,
)
from app.schemas.character import CharacterUpdate
from app.schemas.contact import ContactCreate, ContactUpdate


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


COLE, OTHER = _ctx("cole-token"), _ctx("other-token")


async def _seed(db):
    """Leadbelly (Cole's runner) made Chopper at chargen; Patch is a GM NPC; Rook is another
    player's runner."""
    leadbelly = Character(name="Leadbelly", is_pc=True, owner_token=hash_token("cole-token"))
    rook = Character(name="Rook", is_pc=True, owner_token=hash_token("other-token"))
    db.add_all([leadbelly, rook])
    await db.flush()
    chopper = Character(name="Chopper", is_pc=False, title="Chop Shop Owner", archetype="Chop Shop Owner",
                        background="Owes the Ancients.", notes="GM: informant for Lone Star.",
                        origin_pc_id=leadbelly.id)
    patch = Character(name="Patch", is_pc=False, title="Street Doc")
    db.add_all([chopper, patch])
    await db.flush()
    db.add(Contact(owner_id=leadbelly.id, npc_id=chopper.id, name="Chopper", profession="Chop Shop Owner",
                   contact_type="Contact", loyalty=1))
    await db.commit()
    return SimpleNamespace(leadbelly=leadbelly.id, rook=rook.id, chopper=chopper.id, patch=patch.id)


def _run(tmp_path, name, scenario):
    async def go():
        async with _database(tmp_path / f"{name}.db") as sessions:
            async with sessions() as db:
                ids = await _seed(db)
            async with sessions() as db:
                await scenario(db, ids)
    asyncio.run(go())


def test_owner_edits_contact_profile_and_rename_reaches_contact_list(tmp_path):
    async def scenario(db, ids):
        body = CharacterUpdate(name="Chopper Reyes", archetype="Fixer", background="Ex-Ancient.",
                               contact_skills=["Fence -- Stolen Vehicles"])
        result = await update_character(ids.chopper, body, db, COLE)
        assert result["name"] == "Chopper Reyes"
        assert result["background"] == "Ex-Ancient."      # owner sees the background they write
        assert result["notes"] is None                      # GM notes stay hidden
        contact = (await db.execute(select(Contact).where(Contact.npc_id == ids.chopper))).scalar_one()
        assert (contact.name, contact.profession) == ("Chopper Reyes", "Fixer")
        npc = await db.get(Character, ids.chopper)
        assert npc.notes == "GM: informant for Lone Star."   # untouched
    _run(tmp_path, "owner_edit", scenario)


@pytest.mark.parametrize("field,value", [
    ("connection", 4), ("is_active", False), ("notes", "x"),
    ("source_adventure", "Silver Angel"), ("is_pc", True), ("body", 6),
])
def test_owner_cannot_touch_gm_fields(tmp_path, field, value):
    async def scenario(db, ids):
        with pytest.raises(HTTPException) as exc:
            await update_character(ids.chopper, CharacterUpdate(**{field: value}), db, COLE)
        assert exc.value.status_code == 403
    _run(tmp_path, f"gm_field_{field}", scenario)


def test_other_players_and_other_npcs_are_off_limits(tmp_path):
    async def scenario(db, ids):
        with pytest.raises(HTTPException) as exc:
            await update_character(ids.chopper, CharacterUpdate(name="Mine now"), db, OTHER)
        assert exc.value.status_code == 403
        with pytest.raises(HTTPException) as exc:
            await update_character(ids.patch, CharacterUpdate(name="Patchy"), db, COLE)
        assert exc.value.status_code == 403
    _run(tmp_path, "off_limits", scenario)


def test_inactive_contact_is_hidden_from_its_owner(tmp_path):
    async def scenario(db, ids):
        npc = await db.get(Character, ids.chopper)
        npc.is_active = False
        await db.commit()
        with pytest.raises(HTTPException) as exc:
            await update_character(ids.chopper, CharacterUpdate(name="x"), db, COLE)
        assert exc.value.status_code == 404
    _run(tmp_path, "inactive", scenario)


def test_admin_keeps_full_control(tmp_path):
    async def scenario(db, ids):
        result = await update_character(ids.chopper, CharacterUpdate(connection=4, notes="new"), db,
                                        _ctx(None, admin=True))
        assert (result["connection"], result["notes"]) == (4, "new")
    _run(tmp_path, "admin", scenario)


def test_gm_revokes_and_grants_contact_ownership(tmp_path):
    admin = _ctx(None, admin=True)

    async def scenario(db, ids):
        # Revoked: the former owner can no longer edit it or read its unrevealed background.
        await update_character(ids.chopper, CharacterUpdate(origin_pc_id=None), db, admin)
        with pytest.raises(HTTPException) as exc:
            await update_character(ids.chopper, CharacterUpdate(name="Mine"), db, COLE)
        assert exc.value.status_code == 403
        assert (await get_character(ids.chopper, ctx=COLE, db=db))["background"] is None
        # Granted to another runner: that player now owns it.
        await update_character(ids.chopper, CharacterUpdate(origin_pc_id=ids.rook), db, admin)
        assert (await my_character_ids(db=db, ctx=OTHER))["contact_ids"] == [ids.chopper]
        # Only a runner can be named, and only on an NPC.
        for target, origin in ((ids.chopper, ids.patch), (ids.chopper, 9999), (ids.leadbelly, ids.rook)):
            with pytest.raises(HTTPException) as exc:
                await update_character(target, CharacterUpdate(origin_pc_id=origin), db, admin)
            assert exc.value.status_code == 422
    _run(tmp_path, "gm_origin", scenario)


def test_players_cannot_set_contact_ownership(tmp_path):
    async def scenario(db, ids):
        # Neither on a contact they own nor on their own runner.
        for target in (ids.chopper, ids.leadbelly):
            with pytest.raises(HTTPException) as exc:
                await update_character(target, CharacterUpdate(origin_pc_id=ids.leadbelly), db, COLE)
            assert exc.value.status_code == 403
    _run(tmp_path, "player_origin", scenario)


def test_deleting_a_runner_returns_its_contacts_to_the_gm(tmp_path):
    async def scenario(db, ids):
        await delete_character(ids.leadbelly, db, _ctx(None, admin=True))
        db.expire_all()
        assert (await db.get(Character, ids.chopper)).origin_pc_id is None
    _run(tmp_path, "delete_runner", scenario)


@pytest.mark.parametrize("field", ["loyalty", "connection"])
def test_contact_rating_cannot_be_nulled(field):
    with pytest.raises(ValueError):
        ContactUpdate(**{field: None})
    assert ContactUpdate(name="x").model_dump(exclude_unset=True) == {"name": "x"}


def test_mine_lists_contacts_and_reads_show_owner_the_background(tmp_path):
    async def scenario(db, ids):
        assert await my_character_ids(db=db, ctx=COLE) == {"ids": [ids.leadbelly], "contact_ids": [ids.chopper]}
        assert await my_character_ids(db=db, ctx=OTHER) == {"ids": [ids.rook], "contact_ids": []}
        assert (await get_character(ids.chopper, ctx=COLE, db=db))["background"] == "Owes the Ancients."
        assert (await get_character(ids.chopper, ctx=OTHER, db=db))["background"] is None
        listed = {c["id"]: c for c in await list_characters(None, None, None, ctx=COLE, db=db)}
        assert listed[ids.chopper]["background"] == "Owes the Ancients."
        assert listed[ids.chopper]["origin_pc_id"] == ids.leadbelly
    _run(tmp_path, "reads", scenario)


def test_pc_owner_reads_back_the_background_they_write(tmp_path):
    async def scenario(db, ids):
        result = await update_character(ids.leadbelly, CharacterUpdate(background="Ex-Lone Star."), db, COLE)
        assert result["background"] == "Ex-Lone Star."
        assert (await get_character(ids.leadbelly, ctx=COLE, db=db))["background"] == "Ex-Lone Star."
        listed = {c["id"]: c for c in await list_characters(None, None, None, ctx=COLE, db=db)}
        assert listed[ids.leadbelly]["background"] == "Ex-Lone Star."
        # Still unrevealed to everyone else until the GM turns show_background on.
        assert (await get_character(ids.leadbelly, ctx=OTHER, db=db))["background"] is None
    _run(tmp_path, "pc_background", scenario)


def test_everything_a_player_may_write_is_shown_back_to_them(tmp_path):
    """A field a player can save but not read reloads blank in their form, and the next save
    writes the blank back. Whatever the write whitelists allow, the owner's read must return
    exactly as the GM sees it -- this fails if a new redaction or whitelist entry breaks that."""
    from app.routers.characters import _PLAYER_CONTACT_FIELDS, _PLAYER_WRITABLE_FIELDS

    async def scenario(db, ids):
        org = Organization(name="Ancients")
        db.add(org)
        await db.flush()
        for cid in (ids.leadbelly, ids.chopper):
            char = await db.get(Character, cid)
            char.description, char.background, char.notes = "desc", "bg", "notes"
            char.title, char.nationality, char.gender, char.age = "title", "UCAS", "M", 40
            char.first_name, char.last_name = "First", "Last"   # real name, still hidden
        (await db.get(Character, ids.chopper)).organization_id = org.id
        await db.commit()
        admin = _ctx(None, admin=True)
        for cid, fields in ((ids.leadbelly, _PLAYER_WRITABLE_FIELDS), (ids.chopper, _PLAYER_CONTACT_FIELDS)):
            full = await get_character(cid, ctx=admin, db=db)
            single = await get_character(cid, ctx=COLE, db=db)
            listed = {c["id"]: c for c in await list_characters(None, None, None, ctx=COLE, db=db)}[cid]
            for field in sorted(fields & full.keys()):   # chargen_state has its own endpoint
                assert single[field] == full[field], field
                assert listed[field] == full[field], field
    _run(tmp_path, "round_trip", scenario)


def test_chargen_contacts_record_their_runner(tmp_path):
    async def scenario(db, ids):
        runner = await db.get(Character, ids.rook)
        contacts = [SimpleNamespace(name="Tittle", profession="Bartender", contact_type="Buddy", connection=1, loyalty=3),
                    SimpleNamespace(name="Ancients", profession=None, contact_type="Gang", connection=1, loyalty=1)]
        await _create_dossier_contacts(db, runner, contacts)
        await db.commit()
        npcs = (await db.execute(select(Character).where(Character.name == "Tittle"))).scalars().all()
        assert [n.origin_pc_id for n in npcs] == [ids.rook]
        assert (await db.execute(select(Character).where(Character.name == "Ancients"))).first() is None
    _run(tmp_path, "chargen", scenario)


def test_owner_sets_affiliation_to_a_visible_org_only(tmp_path):
    async def scenario(db, ids):
        ancients = Organization(name="Ancients")
        hidden = Organization(name="Shadow Cabal", is_active=False)
        db.add_all([ancients, hidden])
        await db.commit()
        result = await update_character(ids.chopper, CharacterUpdate(organization_id=ancients.id), db, COLE)
        assert result["organization_id"] == ancients.id
        with pytest.raises(HTTPException) as exc:
            await update_character(ids.chopper, CharacterUpdate(organization_id=hidden.id), db, COLE)
        assert exc.value.status_code == 422
    _run(tmp_path, "affiliation", scenario)


@pytest.mark.parametrize("loyalty,expected", [(1, "Contact"), (2, "Contact"), (3, "Buddy"), (5, "Buddy"), (6, "Follower")])
def test_loyalty_sets_contact_type(tmp_path, loyalty, expected):
    async def scenario(db, ids):
        contact = (await db.execute(select(Contact).where(Contact.npc_id == ids.chopper))).scalar_one()
        updated = await update_contact(contact.id, ContactUpdate(loyalty=loyalty), db, "admin")
        assert updated.contact_type == expected
    _run(tmp_path, f"loyalty_{loyalty}", scenario)


def test_explicit_type_and_org_ties_are_not_rederived(tmp_path):
    async def scenario(db, ids):
        contact = (await db.execute(select(Contact).where(Contact.npc_id == ids.chopper))).scalar_one()
        # A request that sets both (the play sheet's Contact/Buddy toggle) keeps its own type.
        updated = await update_contact(contact.id, ContactUpdate(contact_type="Contact", loyalty=4), db, "admin")
        assert (updated.contact_type, updated.loyalty) == ("Contact", 4)
        gang = Contact(owner_id=ids.rook, name="Ancients", contact_type="Gang", loyalty=1)
        db.add(gang)
        await db.commit()
        assert (await update_contact(gang.id, ContactUpdate(loyalty=6), db, "admin")).contact_type == "Gang"
        # Linking a runner without a type takes it from the Loyalty picked.
        linked = await create_contact(ContactCreate(name="Patch", owner_id=ids.rook, npc_id=ids.patch, loyalty=3), db, "admin")
        assert linked.contact_type == "Buddy"
    _run(tmp_path, "explicit_type", scenario)
