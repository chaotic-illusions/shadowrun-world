"""Headless-browser test: an owned item's name on the play sheet opens what it is.

Armor, weapons and their mounted mods, gear, foci, cyberware and vehicles each open the same stat
block the Buy Gear picker shows (gear-picker.js itemSummaryHtml), at the rating/grade the runner
owns, plus facts about that one line (equipped, grade and Essence, mounted on, bonded to). A line
with no catalog entry says so instead of opening nothing. Same Playwright setup as
tests/test_play_sheet_skills_dom.py.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

from app.data import catalog as cat
from app.routers.catalog import get_foci
from tests.test_character_builder_dom import _browser, _frontend_port, sync_playwright  # noqa: F401 -- fixtures

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import build_rated_text  # noqa: E402

pytestmark = pytest.mark.skipif(sync_playwright is None, reason="playwright not installed")

# The real /catalog/foci response, built before Playwright's event loop is running.
_FOCI = asyncio.run(get_foci())

_CHAR = {
    "id": 7, "name": "Night Shift", "is_pc": True, "is_claimed": True, "race": "Human",
    "body": 3, "quickness": 4, "strength": 3, "charisma": 4, "intelligence": 5, "willpower": 5,
    "reaction": 4, "essence": 5.8, "magic_rating": 0, "good_karma": 0, "karma_pool": 1, "nuyen": 100000,
    "skills": [], "spells": [], "adept_powers": [], "priorities": {}, "version": 1,
    "gear": {
        "armor": [{"n": "Lined Coat", "equipped": True}],
        # Two boxes of the same ammo ahead of the gun: changing the ammo count merges them into one
        # line, which moves the Predator and its Laser Sight up a place in this list.
        "weapons": [{"n": "Regular Ammo"}, {"n": "Regular Ammo"},
                    {"n": "Ares Predator", "id": "w1"}, {"n": "Laser Sight", "hostId": "w1"}],
        "cyber": [{"n": "Datajack", "grade": "Alpha", "baseEss": 0.2, "baseCost": 1000},
                  {"n": "Dermal Plating", "grade": "Standard", "rated": True, "rating": 2, "maxRating": 3,
                   "essTbl": [0.5, 1, 1.5], "costTbl": [6000, 15000, 45000]},
                  {"n": "Vehicle Control Rig", "grade": "Standard", "rated": True, "rating": 2, "maxRating": 3,
                   "essTbl": [2, 3, 5], "costTbl": [12000, 60000, 300000]},
                  {"n": "Cyber Eye Replacement", "grade": "Standard", "baseEss": 0.2, "baseCost": 5000}],
        "bio": [{"n": "Symbiotes", "rated": True, "rating": 1, "maxRating": 3, "essTbl": [0.4, 0.7, 1]}],
        "gear": [{"n": "Medkit"}, {"n": "Grandma's Lucky Thermos", "notes": "Hand-entered by the GM"},
                 {"n": "Optical Memory Chip (OMC)", "rated": True, "rating": 3}],
        "foci": [{"n": "Power Focus", "rating": 2}],
        "vehicles": [{"n": "Aerodesign Systems Condor LDSD-41"}],
    },
    "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z",
}


def _route(route, request=None, foci_fail=None):
    req, url = route.request, route.request.url
    path = url.split("?")[0]
    if path.endswith((".js", ".css", ".html")) or "/fonts/" in path:
        route.continue_()
    elif "/auth/verify" in url:
        route.fulfill(json={"is_admin": True, "is_user": False, "is_default_password": False})
    elif "/catalog/vehicle-classes" in url:
        route.fulfill(json={"classes": cat.get_vehicle_classes()})
    elif "/catalog/rules" in url:
        route.fulfill(json=cat.get_rules())
    elif "/catalog/books" in url:
        route.fulfill(json={"enabled": [], "core": {"code": "SR2", "name": "SR2"}, "official": []})
    elif "/catalog/foci" in url:
        if foci_fail and foci_fail[0] > 0:
            foci_fail[0] -= 1
            route.fulfill(status=503, json={"detail": "down"})
        else:
            route.fulfill(json=_FOCI)
    elif "/catalog/skill-specs" in url:
        route.fulfill(json={"skills": [], "specs": cat.get_skill_specs()})
    elif "/catalog/" in url:
        name = path.split("/catalog/")[1].strip("/")
        items = cat.get_catalog(name) if name in cat.ITEM_CATALOGS else []
        route.fulfill(json={"catalog": name, "count": len(items), "items": items})
    elif path.endswith("/characters/mine"):
        route.fulfill(json={"ids": [7]})
    elif path.endswith("/characters/7") and req.method == "PATCH":
        route.fulfill(json={**_CHAR, **req.post_data_json})
    elif path.endswith("/characters/7"):
        route.fulfill(json=_CHAR)
    elif "chargen-state" in url or "deck-builder-state" in url:
        route.fulfill(json={"state": {}})
    elif any(m in url for m in ("/characters", "/contacts", "/runs", "/organizations", "/locations")):
        route.fulfill(json=[])
    else:
        route.continue_()


def _link(scope, bucket, name, k=0):
    """The info link for the k-th owned line called `name` in CHAR.gear[bucket], inside `scope`."""
    return f'{scope} [data-owninfo="{bucket}"][data-own-n="{name}"][data-own-k="{k}"]'


def _load(_browser, _frontend_port, route=_route):
    ctx = _browser.new_context()
    ctx.add_init_script("localStorage.clear(); sessionStorage.clear(); localStorage.setItem('sr_admin_token','tok');")
    pg = ctx.new_page()
    errors: list[str] = []
    pg.on("pageerror", lambda exc: errors.append(str(exc)))
    pg.route("**/*", route)
    pg.goto(f"http://127.0.0.1:{_frontend_port}/play-sheet.html?id=7")
    pg.wait_for_selector(_link("#armorList", "armor", "Lined Coat"), timeout=15000)
    return ctx, pg, errors


def _open(pg, selector):
    pg.locator(selector).first.click()
    pg.wait_for_selector("#_sharedInfoOverlay", state="visible", timeout=5000)
    title, body = pg.inner_text("#_sharedInfoTitle"), pg.inner_text("#_sharedInfoBody")
    pg.locator("#_sharedInfoClose").click()
    pg.wait_for_selector("#_sharedInfoOverlay", state="hidden", timeout=5000)
    return title, body


def test_owned_item_names_open_their_stat_block(_browser, _frontend_port):
    ctx, pg, errors = _load(_browser, _frontend_port)

    title, body = _open(pg, _link("#armorList", "armor", "Lined Coat"))
    assert title == "// Lined Coat"
    assert "duster-style coat" in body and "Equipped" in body
    assert "Cost" not in body and "700" not in body   # an owned item's popup carries no price

    # Alpha grade: the catalog's 0.2 Essence at Alpha's 0.8 -> 0.16, on the summary and the line.
    title, body = _open(pg, _link("#cyberList", "cyber", "Datajack"))
    assert title == "// Datajack"
    assert "cyber-conscious" in body and "Alpha grade" in body and "0.16" in body

    # What it does, at the owned rating: the effect with the rating filled in, the Essence at that
    # rating, and none of the per-rating tables the picker's raw dump shows.
    title, body = _open(pg, _link("#cyberList", "cyber", "Dermal Plating"))
    assert title == "// Dermal Plating 2"
    assert "The character's Body is increased by 2." in body and "Not compatible with orthoskin" in body
    assert "by the rating" not in body
    assert "Essence 1" in body and "15,000" not in body
    assert "costTbl" not in body and "modsTbl" not in body

    title, body = _open(pg, _link("#cyberList", "cyber", "Vehicle Control Rig"))
    assert title == "// Vehicle Control Rig 2"
    assert "+4 Reaction while rigging." in body and "+2D6 Initiative while controlling a vehicle" in body
    assert "Each level" not in body and "Essence 3" in body

    # Rules that merely mention a cost stay; only lines that are a price are left out.
    title, body = _open(pg, _link("#cyberList", "cyber", "Cyber Eye Replacement"))
    assert "up to 0.5 Essence Cost without further Essence loss" in body
    title, body = _open(pg, _link("#cyberList", "bio", "Symbiotes"))
    assert title == "// Symbiotes 1" and "Heal in 90% of normal time" in body
    assert "triple normal food cost" in body

    title, body = _open(pg, _link("#gearList", "gear", "Optical Memory Chip (OMC)"))
    assert title == "// Optical Memory Chip (OMC) 3"
    assert "Holds 300 Mp" in body and "per Mp" not in body

    title, body = _open(pg, _link("#weaponsTbl", "weapons", "Ares Predator"))
    assert title == "// Ares Predator"
    # The mounted Laser Sight is clickable from the weapon's Mods column and says where it sits.
    title, body = _open(pg, _link("#weaponsTbl", "weapons", "Laser Sight"))
    assert title == "// Laser Sight" and "Mounted on Ares Predator" in body

    title, body = _open(pg, _link("#gearList", "gear", "Medkit"))
    assert title == "// Medkit" and "Biotech" in body
    assert "new drugs cost" in body   # a running cost of owning it, not its price

    title, body = _open(pg, _link("#gearList", "foci", "Power Focus"))
    assert title == "// Power Focus" and "Rating 2" in body and "Bonding" in body
    assert "+2 dice to the Magic Pool" in body and "+Rating" not in body

    title, body = _open(pg, _link("#gearList", "gear", "Grandma's Lucky Thermos"))
    assert "No catalog entry" in body and "Hand-entered by the GM" in body

    title, body = _open(pg, _link("#vehName", "vehicles", "Aerodesign Systems Condor LDSD-41"))
    assert title == "// Aerodesign Systems Condor LDSD-41" and "Primary vehicle" in body

    assert errors == [], f"JS errors on the play sheet: {errors}"
    ctx.close()


def test_links_still_open_their_item_after_an_ammo_merge(_browser, _frontend_port):
    """Changing an ammo count merges that ammo's lines and saves without re-rendering the weapons
    table, so a link must not depend on where its line sits in the list."""
    ctx, pg, errors = _load(_browser, _frontend_port)
    count = pg.locator('#ammoGrid .ammo-count[data-ammo-n="Regular Ammo"]')
    count.fill("15")
    count.dispatch_event("change")
    pg.wait_for_function("() => CHAR.gear.weapons.length === 3", timeout=5000)

    title, _ = _open(pg, _link("#weaponsTbl", "weapons", "Ares Predator"))
    assert title == "// Ares Predator"
    title, body = _open(pg, _link("#weaponsTbl", "weapons", "Laser Sight"))
    assert title == "// Laser Sight" and "Mounted on Ares Predator" in body
    title, _ = _open(pg, _link("#ammoGrid", "weapons", "Regular Ammo"))
    assert title == "// Regular Ammo"
    assert errors == [], f"JS errors on the play sheet: {errors}"
    ctx.close()


def test_focus_popup_retries_after_a_failed_catalog_load(_browser, _frontend_port):
    """A failed /catalog/foci says so, and isn't remembered: the next click loads it."""
    fails = [1]
    ctx, pg, errors = _load(_browser, _frontend_port, lambda route: _route(route, foci_fail=fails))
    focus = _link("#gearList", "foci", "Power Focus")
    title, body = _open(pg, focus)
    assert "Couldn't load the catalog" in body and "No catalog entry" not in body
    title, body = _open(pg, focus)
    assert "+2 dice to the Magic Pool" in body
    assert errors == [], f"JS errors on the play sheet: {errors}"
    ctx.close()


def test_picker_says_owned_and_labels_chip_sizes(_browser, _frontend_port):
    """An armor piece already owned shows a disabled cyan "Owned" where the green Buy was, and
    buying the last allowed copy turns Buy into Owned on the spot; the blank Optical Memory Chip
    (VR2's 5 nuyen per Mp) turns up on a "chip" search in the Gear tab, with its size on each
    rating step."""
    ctx, pg, errors = _load(_browser, _frontend_port)
    pg.locator("#manageArmorBtn").click()
    pg.locator('[data-buy-shortcut="armor"]').click()
    pg.locator('#gcList [data-pick="Lined Coat"]').click()
    buy = pg.locator("#gcBuy")
    assert buy.text_content() == "Owned" and buy.is_disabled()
    assert "btn-cyan" in buy.get_attribute("class") and "btn-green" not in buy.get_attribute("class")
    pg.locator('#gcList [data-pick="Armor Vest"]').click()
    assert buy.text_content() == "Buy" and buy.is_enabled() and "btn-green" in buy.get_attribute("class")
    buy.click()
    pg.wait_for_function("() => document.querySelector('#gcBuy').textContent === 'Owned'", timeout=5000)
    assert buy.is_disabled() and "btn-cyan" in buy.get_attribute("class")
    assert pg.locator("#gcBuyMsg").text_content() == "Purchased!"

    pg.locator('#gcTabs [data-cat="gear"]').click()
    pg.fill("#gcSearch", "chip")
    pg.wait_for_selector('#gcList [data-pick="Optical Memory Chip (OMC)"]', timeout=5000)
    assert pg.locator('#gcList [data-pick="Optical Code Chip (OCC)"]').count() == 0
    pg.locator('#gcList [data-pick="Optical Memory Chip (OMC)"]').click()
    labels = pg.eval_on_selector("#gcRating", "el => Array.from(el.options).map(o => o.textContent)")
    assert labels[0] == "R1 (100 Mp)" and labels[-1] == "R10 (1,000 Mp)"
    pg.select_option("#gcRating", "3")
    assert "1,500" in pg.inner_text("#gcInsp")   # 300 Mp at 5 nuyen per Mp
    assert errors == [], f"JS errors on the play sheet: {errors}"
    ctx.close()


def test_rated_text_fills_in_at_every_rating(_browser, _frontend_port):
    """The page's own fill-in code (itemSummaryHtml) leaves no {..} template in the description,
    effect or notes of any rated item, at any rating it can have."""
    items = [{"cat": name, "item": it} for name in ("cyberware", "bioware", "gear")
             for it in cat.get_catalog(name) if it.get("descR") or it.get("effectR") or it.get("notesR")]
    assert len(items) > 50
    ctx, pg, errors = _load(_browser, _frontend_port)
    bad = pg.evaluate("""entries => {
      const bad = [], box = document.createElement('div');
      for (const { cat, item } of entries) {
        for (let r = 1; r <= (Number(item.maxRating) || 1); r++) {
          box.innerHTML = initGearPicker.itemSummaryHtml(item, cat, { rating: r });
          box.querySelectorAll('.gc-desc, .gc-blk li').forEach(el => {
            if (/[{}]|undefined|NaN/.test(el.textContent)) bad.push(`${item.n} R${r}: ${el.textContent}`);
          });
        }
      }
      return bad;
    }""", items)
    assert bad == []
    assert errors == [], f"JS errors on the play sheet: {errors}"
    ctx.close()


def test_rated_text_matches_its_rules():
    """descR/effectR/notesR are what tools/build_rated_text.py makes from each item's effect and
    notes: editing one without the other fails here (rerun the tool)."""
    assert build_rated_text.build(write=False) == []


def test_optical_memory_chip_is_core():
    """The OMC is an SR2 core item, so it's buyable with no optional sourcebook switched on."""
    names = {it["n"] for it in cat.filter_catalog("gear", [])}
    assert "Optical Memory Chip (OMC)" in names
