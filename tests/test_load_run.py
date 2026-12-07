"""tools/load_run.py: the template parses, and the payload builders turn a write-up into the
records the API expects (no network)."""

import tomllib
from pathlib import Path

import pytest

from tools.load_run import LoadError, build_changes, build_gm_notes, discord_line, knock_ons

ROOT = Path(__file__).resolve().parent.parent

PCS = {"cascade": {"id": 2, "name": "Cascade"}, "johnny": {"id": 1905, "name": "Johnny"}}
ORGS = {"fuchi industrial electronics": {"id": 4, "name": "Fuchi Industrial Electronics",
                                         "ally_ids": [], "enemy_ids": [5]},
        "renraku computer systems": {"id": 5, "name": "Renraku Computer Systems",
                                     "ally_ids": [], "enemy_ids": [4]}}


def test_template_parses_and_names_every_section():
    cfg = tomllib.loads((ROOT / "tools" / "run_template.toml").read_text(encoding="utf-8"))
    for key in ("title", "session_date", "outcome", "objective", "result", "runners", "tags"):
        assert key in cfg["run"]
    assert {"secrets", "background", "recovered", "summary_as_submitted", "clarifications"} <= set(cfg["gm_notes"])
    assert cfg["options"]["record_rejected_knock_ons"] is False


def test_changes_expand_runners_and_resolve_names_loosely():
    cfg = {"change": [
        {"runners": ["cascade", "  JOHNNY "], "type": "street_cred", "delta": 1, "reason": "r"},
        {"runners": ["Johnny"], "type": "org_standing", "org": "fuchi  industrial electronics", "delta": -2},
    ]}
    out = build_changes(cfg, PCS, ORGS)
    assert [(c["character_name"], c["type"], c["delta"], c["org_id"]) for c in out] == [
        ("Cascade", "street_cred", 1, None), ("Johnny", "street_cred", 1, None),
        ("Johnny", "org_standing", -2, 4)]
    assert out[2]["org_name"] == "Fuchi Industrial Electronics"


@pytest.mark.parametrize("entry, message", [
    ({"runners": ["Nobody"], "type": "street_cred", "delta": 1}, "Unknown runner"),
    ({"runners": ["Johnny"], "type": "org_standing", "delta": -1}, "needs org"),
    ({"runners": ["Johnny"], "type": "org_standing", "org": "Ares", "delta": -1}, "Unknown organization"),
    ({"runners": ["Johnny"], "type": "fame", "delta": 1}, "Unknown change type"),
])
def test_bad_changes_stop_with_a_clear_message(entry, message):
    with pytest.raises(LoadError, match=message):
        build_changes({"change": [entry]}, PCS, ORGS)


def test_knock_ons_mirror_the_server_ripple_direction():
    out = knock_ons(build_changes({"change": [
        {"runners": ["Johnny"], "type": "org_standing", "org": "Fuchi Industrial Electronics", "delta": -2}]},
        PCS, ORGS), {o["id"]: o for o in ORGS.values()})
    assert [(c["org_name"], c["delta"], c["ripple"]) for c in out] == [("Renraku Computer Systems", 1, True)]


def test_gm_notes_follow_the_food_fight_layout():
    cfg = {"gm_notes": {"secrets": ["S1"], "background": ["B1"], "recovered": ["R1"],
                        "summary_as_submitted": "\nRaw.\n", "clarifications": ["C1"]},
           "change": [{"type": "org_standing"}]}
    notes = build_gm_notes(cfg, {"Johnny": 5})
    assert notes.split("\n\n") == [
        "SECRET -- S1", "BACKGROUND -- B1", "RECOVERED -- R1",
        "KARMA -- Johnny 5. Applied to each Dossier through the run.",
        "KNOCK-ONS -- The automatic ally/rival standing changes were not applied.",
        "--- GM RUN SUMMARY AS SUBMITTED ---", "Raw.", "GM clarifications:\n- C1"]


def test_tracked_threads_are_listed_in_the_gm_notes():
    cfg = {"run": {"tracked_consequences": ["  A thread to watch. "]}, "gm_notes": {"secrets": ["S1"]}}
    assert build_gm_notes(cfg, {}).split("\n\n") == ["SECRET -- S1", "TRACKED -- A thread to watch."]


def test_discord_line_is_one_line():
    line = discord_line({"title": "Silver Angel", "payout": "50,000 each."}, {"Cascade": 4, "Johnny": 5})
    assert line == ("**Silver Angel** -- Nuyen: 50,000 each. "
                    "Karma (already on your Dossier): Cascade 4, Johnny 5.")
    assert "\n" not in line
    assert discord_line({"title": "Quiet Night"}, {}) == "**Quiet Night**"
