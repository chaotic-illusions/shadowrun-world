"""Permanent attribute losses (SR2 p.113, Deadly Wounds and Permanent Damage).

The GM records a lost point: it comes off the attribute's column and lowers that attribute's racial
maximum (the play sheet reads the list). Reaction has no column. Undo puts the point back. Calls
the real router functions against a throwaway DB, same pattern as tests/test_real_names.py.
"""

import asyncio
from contextlib import asynccontextmanager

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth.dependencies import get_admin_token
from app.db.base import Base
from app.main import app
from app.models.character import Character
from app.routers.characters import get_character, record_attribute_loss, remove_attribute_loss
from app.schemas.character import AttributeLossCreate, CharacterUpdate

ADMIN = {"is_admin": True, "is_user": False, "user_token": None, "view_as_player": False}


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


async def _leadbelly(sessions, **attrs):
    async with sessions() as db:
        char = Character(name="Leadbelly", is_pc=True, race="Troll", body=10, quickness=3, strength=9,
                         charisma=1, intelligence=1, willpower=3, **attrs)
        db.add(char)
        await db.commit()
        return char.id


def test_recording_a_loss_lowers_the_attribute_and_lists_it(tmp_path):
    async def scenario():
        async with _database(tmp_path / "loss.db") as sessions:
            cid = await _leadbelly(sessions)
            async with sessions() as db:
                out = await record_attribute_loss(
                    cid, AttributeLossCreate(attr="quickness", reason=" Deadly wound, Landslide "), db, "gm")
            assert out["quickness"] == 2
            assert out["version"] == 2   # 1 on insert (version_id_col), +1 for the loss
            [loss] = out["attribute_losses"]
            assert loss["attr"] == "quickness" and loss["reason"] == "Deadly wound, Landslide"
            assert loss["id"] and loss["recorded"]
            async with sessions() as db:   # persisted, and every reader sees it
                read = await get_character(cid, ADMIN, db)
            assert read["quickness"] == 2 and read["attribute_losses"] == [loss]

    asyncio.run(scenario())


def test_reaction_loss_has_no_column_to_lower(tmp_path):
    async def scenario():
        async with _database(tmp_path / "loss.db") as sessions:
            cid = await _leadbelly(sessions)
            async with sessions() as db:
                out = await record_attribute_loss(cid, AttributeLossCreate(attr="reaction", reason="Nerve damage"), db, "gm")
            assert (out["quickness"], out["intelligence"]) == (3, 1)
            assert [x["attr"] for x in out["attribute_losses"]] == ["reaction"]

    asyncio.run(scenario())


def test_undo_restores_the_point_and_only_that_entry(tmp_path):
    async def scenario():
        async with _database(tmp_path / "loss.db") as sessions:
            cid = await _leadbelly(sessions)
            async with sessions() as db:
                await record_attribute_loss(cid, AttributeLossCreate(attr="quickness", reason="First"), db, "gm")
            async with sessions() as db:
                out = await record_attribute_loss(cid, AttributeLossCreate(attr="body", reason="Second"), db, "gm")
            assert (out["quickness"], out["body"]) == (2, 9)
            body_loss = out["attribute_losses"][1]
            async with sessions() as db:
                out = await remove_attribute_loss(cid, body_loss["id"], db, "gm")
            assert (out["quickness"], out["body"]) == (2, 10)
            assert [x["reason"] for x in out["attribute_losses"]] == ["First"]
            async with sessions() as db:
                with pytest.raises(HTTPException) as exc:
                    await remove_attribute_loss(cid, body_loss["id"], db, "gm")
            assert exc.value.status_code == 404

    asyncio.run(scenario())


def test_an_attribute_at_1_cannot_lose_a_point(tmp_path):
    async def scenario():
        async with _database(tmp_path / "loss.db") as sessions:
            cid = await _leadbelly(sessions)
            async with sessions() as db:
                with pytest.raises(HTTPException) as exc:
                    await record_attribute_loss(cid, AttributeLossCreate(attr="intelligence", reason="x"), db, "gm")
            assert exc.value.status_code == 422
            async with sessions() as db:
                read = await get_character(cid, ADMIN, db)
            assert read["intelligence"] == 1 and read["attribute_losses"] == []

    asyncio.run(scenario())


def test_a_stale_character_is_refused_not_overwritten(tmp_path):
    """The write is guarded on version: a save that landed in between makes it a 409."""
    async def scenario():
        async with _database(tmp_path / "loss.db") as sessions:
            cid = await _leadbelly(sessions)
            async with sessions() as db:
                stale = await db.get(Character, cid)
                async with sessions() as other:
                    fresh = await other.get(Character, cid)
                    fresh.version = 5
                    await other.commit()
                from app.routers.characters import _write_attribute_losses
                with pytest.raises(HTTPException) as exc:
                    await _write_attribute_losses(db, stale, [{"id": "x", "attr": "body"}], {"body": -1})
            assert exc.value.status_code == 409
            async with sessions() as db:
                read = await get_character(cid, ADMIN, db)
            assert read["body"] == 10 and read["attribute_losses"] == []

    asyncio.run(scenario())


def test_bad_input_is_rejected():
    with pytest.raises(ValidationError):
        AttributeLossCreate(attr="magic", reason="x")
    with pytest.raises(ValidationError):
        AttributeLossCreate(attr="body", reason="   ")


def test_losses_are_gm_only_and_not_patchable():
    routes = [r for r in app.routes if getattr(r, "path", "").startswith("/characters/{character_id}/attribute-losses")]
    assert {m for r in routes for m in r.methods} == {"POST", "DELETE"}
    for r in routes:
        assert get_admin_token in [d.call for d in r.dependant.dependencies]
    # A player's (or the builder's) character PATCH can't write the list.
    assert "attribute_losses" not in CharacterUpdate.model_fields
