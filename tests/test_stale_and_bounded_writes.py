"""Writes that must not erase or outgrow what the server holds (code review 2026-12-12).

- A play-sheet PATCH computed from a stale copy is refused once Karma was awarded meanwhile.
- The Karma Pool moves only by awards and donations: a player's dossier can't set it, a draft can't
  donate, and donations stop at the Team Karma cap. The GM's Team Karma edit can't erase a donation.
- Reputation reads never fail on an out-of-range row, and every read shows decayed heat.
- Deleting a runner drops its run Karma records.
Router functions are called directly on a throwaway database (same pattern as test_karma_pool.py).
"""
import asyncio
from datetime import date

import pytest
from fastapi import HTTPException

from app.models.adventure_log import AdventureLog
from app.models.campaign import CampaignState
from app.models.character import Character
from app.models.reputation import Reputation
from app.routers.campaign import put_team_karma
from app.routers.characters import (
    award_karma, create_character_dossier, delete_character, donate_karma, get_character_reputation,
    update_character,
)
from app.routers.reputation import list_reputations
from app.schemas.campaign import TeamKarmaSet
from app.schemas.character import CharacterUpdate, DossierCommit, KarmaAward, KarmaDonation
from tests.test_karma_pool import GM, RUNNER, _database, _runner, _team_karma


def test_a_patch_from_a_stale_copy_is_refused_after_an_award(tmp_path):
    async def scenario():
        async with _database(tmp_path / "stale.db") as sessions:
            char_id = await _runner(sessions, good_karma=10)
            async with sessions() as db:
                loaded = (await db.get(Character, char_id)).version
            async with sessions() as db:
                await award_karma(char_id, KarmaAward(karma=5), db, GM)
            # The sheet spends 4 from the 10 it loaded: writing 6 would erase the award.
            async with sessions() as db:
                with pytest.raises(HTTPException) as e:
                    await update_character(char_id, CharacterUpdate(good_karma=6, expected_version=loaded), db, RUNNER)
                assert e.value.status_code == 409
            async with sessions() as db:
                char = await db.get(Character, char_id)
                assert char.good_karma == 15
                got = await update_character(char_id, CharacterUpdate(good_karma=11, expected_version=char.version),
                                             db, RUNNER)
                assert got["good_karma"] == 11
    asyncio.run(scenario())


@pytest.mark.parametrize("race,pool", [("Human", 1), ("Elf", 2)])
def test_a_players_dossier_starts_at_the_rules_karma_pool(tmp_path, race, pool):
    async def scenario():
        async with _database(tmp_path / "pool.db") as sessions:
            async with sessions() as db:
                body = DossierCommit(name="Greedy", race=race, is_draft=True, karma_pool=100000)
                got = await create_character_dossier(body, db, RUNNER)
            assert got["karma_pool"] == pool
    asyncio.run(scenario())


def test_a_draft_cannot_donate_karma(tmp_path):
    async def scenario():
        async with _database(tmp_path / "draft.db") as sessions:
            char_id = await _runner(sessions, karma_pool=5, is_draft=True)
            async with sessions() as db:
                with pytest.raises(HTTPException) as e:
                    await donate_karma(char_id, KarmaDonation(points=5), db, RUNNER)
            assert e.value.status_code == 400
            assert await _team_karma(sessions) in (None, 0)
    asyncio.run(scenario())


def test_donations_stop_at_the_team_karma_cap(tmp_path):
    async def scenario():
        async with _database(tmp_path / "cap.db") as sessions:
            char_id = await _runner(sessions, karma_pool=5)
            async with sessions() as db:
                db.add(CampaignState(id=1, current_tick=0, team_karma=998))
                await db.commit()
            async with sessions() as db:
                with pytest.raises(HTTPException) as e:
                    await donate_karma(char_id, KarmaDonation(points=2), db, RUNNER)
            assert e.value.status_code == 422
            assert await _team_karma(sessions) == 998
            async with sessions() as db:
                assert (await db.get(Character, char_id)).karma_pool == 5   # nothing taken
    asyncio.run(scenario())


def test_the_gms_team_karma_edit_cannot_erase_a_donation(tmp_path):
    async def scenario():
        async with _database(tmp_path / "edit.db") as sessions:
            char_id = await _runner(sessions, karma_pool=3)
            async with sessions() as db:
                db.add(CampaignState(id=1, current_tick=0, team_karma=4))
                await db.commit()
            async with sessions() as db:   # the player donates while the GM is typing 6 over the 4
                await donate_karma(char_id, KarmaDonation(points=3), db, RUNNER)
            async with sessions() as db:
                with pytest.raises(HTTPException) as e:
                    await put_team_karma(TeamKarmaSet(team_karma=6, expected=4), db, "gm")
            assert e.value.status_code == 409
            assert await _team_karma(sessions) == 7
            async with sessions() as db:
                assert (await put_team_karma(TeamKarmaSet(team_karma=6, expected=7), db, "gm")).team_karma == 6
    asyncio.run(scenario())


def test_reputation_reads_survive_rows_outside_the_scales(tmp_path):
    async def scenario():
        async with _database(tmp_path / "rep.db") as sessions:
            char_id = await _runner(sessions)
            async with sessions() as db:
                db.add(Reputation(character_id=char_id, street_cred=25, notoriety=30))
                await db.commit()
            async with sessions() as db:
                rows = await list_reputations(character_id=None, ctx=GM, db=db)
            assert rows[0]["street_cred"] == 25
    asyncio.run(scenario())


def test_a_runners_reputation_shows_decayed_heat(tmp_path):
    async def scenario():
        async with _database(tmp_path / "decay.db") as sessions:
            char_id = await _runner(sessions)
            async with sessions() as db:
                db.add(CampaignState(id=1, current_tick=60, team_karma=0))
                db.add(Reputation(character_id=char_id, heat=8, heat_stamped_tick=0,
                                  public_awareness=7, pa_stamped_tick=0))
                await db.commit()
            async with sessions() as db:
                rep = await get_character_reputation(char_id, db, GM)
                listed = (await list_reputations(character_id=char_id, ctx=GM, db=db))[0]
            assert rep["heat"] < 8 and rep["public_awareness"] < 7
            assert (rep["heat"], rep["public_awareness"]) == (listed["heat"], listed["public_awareness"])
    asyncio.run(scenario())


def test_deleting_a_runner_drops_its_run_karma_records(tmp_path):
    async def scenario():
        async with _database(tmp_path / "del.db") as sessions:
            char_id = await _runner(sessions)
            async with sessions() as db:
                db.add(AdventureLog(title="Run", session_date=date(2026, 12, 1), objective="o", result="r",
                                    karma_awards={str(char_id): 5, "999": 3}))
                await db.commit()
            async with sessions() as db:
                await delete_character(char_id, db, GM)
            async with sessions() as db:
                log = await db.get(AdventureLog, 1)
                assert log.karma_awards == {"999": 3}
    asyncio.run(scenario())
