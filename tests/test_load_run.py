"""tools/load_run.py: the template parses, the payload builders turn a write-up into the records
the API expects, and load()/main() write only what they should (against a fake site)."""

import json
import tomllib
from pathlib import Path

import httpx
import pytest

from tools import load_run
from tools.load_run import LoadError, Site, build_changes, build_gm_notes, discord_line, knock_ons, load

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


# -- load() and main() against a fake site (httpx.MockTransport) ---------------------------------

CFG = {
    "run": {"title": "Night Shift", "session_date": "2026-12-01", "outcome": "success",
            "objective": "Get in.", "result": "Got out.", "runners": ["Ace"]},
    "rename": [{"character": "Rook", "to": "Ace"}],
    "karma": {"Ace": 4},
}


def _site(dry_run=False, runs=(), fail=None):
    """A Site whose requests go to a fake server; returns it and the list of (method, path, body)."""
    sent = []
    data = {"/runs/": [{"title": t} for t in runs], "/characters/": [{"id": 7, "name": "Rook", "is_pc": True}],
            "/organizations/": [], "/locations/": []}

    def handler(request: httpx.Request):
        body = json.loads(request.content) if request.content else None
        sent.append((request.method, request.url.path, body))
        if fail and (request.method, request.url.path) == fail:
            return httpx.Response(500, text="boom")
        if request.method == "GET":
            return httpx.Response(200, json=data[request.url.path])
        if request.url.path == "/runs/":
            return httpx.Response(201, json={"id": 42, "run_number": 3})
        return httpx.Response(200, json={})

    site = Site("http://127.0.0.1:8766", "token", dry_run)
    site.client = httpx.Client(base_url="http://127.0.0.1:8766", transport=httpx.MockTransport(handler))
    return site, sent


def test_a_dry_run_writes_nothing():
    site, sent = _site(dry_run=True)
    load(CFG, site)
    assert {m for m, _p, _b in sent} == {"GET"}


def test_a_second_load_stops_at_the_title_before_writing():
    site, sent = _site(runs=["night  SHIFT"])
    with pytest.raises(LoadError, match="already exists"):
        load(CFG, site)
    assert {m for m, _p, _b in sent} == {"GET"}


def test_karma_goes_to_the_renamed_runner_on_the_logged_run():
    site, sent = _site()
    load(CFG, site)
    writes = [(m, p, b) for m, p, b in sent if m != "GET"]
    assert writes[0] == ("PATCH", "/characters/7", {"name": "Ace"})
    assert ("PUT", "/runs/42/karma", {"awards": {"7": 4}}) in writes


def test_a_failure_after_the_run_is_logged_says_so():
    site, _ = _site(fail=("PUT", "/runs/42/karma"))
    with pytest.raises(LoadError, match=r"WAS logged \(run #3, id 42\)"):
        load(CFG, site)


def test_a_non_local_site_needs_live(monkeypatch, tmp_path):
    monkeypatch.setenv("SR_ADMIN_TOKEN", "token")
    monkeypatch.setattr("sys.argv", ["load_run.py", str(tmp_path / "x.toml"), "--base", "https://example.org"])
    assert load_run.main() == 2
