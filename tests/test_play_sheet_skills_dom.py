"""Headless-browser test of the play sheet's Manage Skills (SR2 p.190 karma improvement).

Loads frontend/play-sheet.html with the API stubbed, buys a second Concentration and a
Specialization, raises the general skill and a language, commits, and checks what was PATCHed:
new parts start one above what they build on, the general skill is never lowered, and the karma
spent matches the book. Same Playwright setup as tests/test_character_builder_dom.py.
"""
from __future__ import annotations

import json

import pytest

from app.data import catalog as cat
from tests.test_character_builder_dom import _browser, _frontend_port, sync_playwright  # noqa: F401 -- fixtures

pytestmark = pytest.mark.skipif(sync_playwright is None, reason="playwright not installed")

_CHAR = {
    "id": 7, "name": "Night Shift", "is_pc": True, "is_claimed": True, "race": "Human",
    "body": 3, "quickness": 4, "strength": 3, "charisma": 4, "intelligence": 5, "willpower": 5,
    "reaction": 4, "essence": 6.0, "magic_rating": 0, "good_karma": 30, "karma_pool": 1, "nuyen": 100,
    "skills": [
        {"name": "Firearms", "attr": "quickness", "group": "combat", "rating": 2,
         "concs": [{"name": "Pistols", "rating": 4}], "specs": []},
        {"name": "Spanish", "attr": "intelligence", "group": "language", "rating": 2, "concs": [], "specs": []},
    ],
    "gear": {"weapons": [{"n": "Ares Predator"}, {"n": "Defiance T-250"}]},
    "spells": [], "adept_powers": [], "priorities": {},
    "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z",
}


def _route_for(patches):
    def _route(route):
        req, url = route.request, route.request.url
        path = url.split("?")[0]
        if path.endswith((".js", ".css", ".html")) or "/fonts/" in path:
            route.continue_()
        elif "/auth/verify" in url:
            route.fulfill(json={"is_admin": True, "is_user": False, "is_default_password": False})
        elif "/catalog/skill-specs" in url:
            skills = [{"n": s.get("n"), "attr": s.get("attr"), "group": s.get("group"), "conc": s.get("conc", [])}
                      for s in cat.get_rules().get("skills", [])]
            route.fulfill(json={"skills": skills, "specs": cat.get_skill_specs()})
        elif "/catalog/vehicle-classes" in url:
            route.fulfill(json={"classes": cat.get_vehicle_classes()})
        elif "/catalog/rules" in url:
            route.fulfill(json=cat.get_rules())
        elif "/catalog/books" in url:
            route.fulfill(json={"enabled": [], "core": {"code": "SR2", "name": "SR2"}, "official": []})
        elif "/catalog/" in url:
            name = path.split("/catalog/")[1].strip("/")
            items = cat.get_catalog(name) if name in cat.ITEM_CATALOGS else []
            route.fulfill(json={"catalog": name, "count": len(items), "items": items})
        elif path.endswith("/characters/mine"):
            route.fulfill(json={"ids": [7]})
        elif path.endswith("/characters/7") and req.method == "PATCH":
            patches.append(req.post_data_json)
            route.fulfill(json={**_CHAR, **req.post_data_json})
        elif path.endswith("/characters/7"):
            route.fulfill(json=_CHAR)
        elif "chargen-state" in url or "deck-builder-state" in url:
            route.fulfill(json={"state": {}})
        elif any(m in url for m in ("/characters", "/contacts", "/runs", "/organizations", "/locations")):
            route.fulfill(json=[])
        else:
            route.continue_()
    return _route


def test_manage_skills_buys_concentrations_and_specializations_with_karma(_browser, _frontend_port):
    ctx = _browser.new_context()
    ctx.add_init_script("localStorage.clear(); sessionStorage.clear(); localStorage.setItem('sr_admin_token','tok');")
    pg = ctx.new_page()
    errors: list[str] = []
    patches: list[dict] = []
    pg.on("pageerror", lambda exc: errors.append(str(exc)))
    pg.route("**/*", _route_for(patches))
    pg.goto(f"http://127.0.0.1:{_frontend_port}/play-sheet.html?id=7")
    pg.wait_for_selector("#skillList .sk-row", timeout=15000)
    pg.locator("#manageSkillsBtn").click()
    pg.wait_for_selector('[data-addconc="0"]', timeout=5000)

    # Concentrations offered: the web's, less Pistols; priced at general+1 = 3 for ceil(4.5) = 5.
    conc_opts = pg.eval_on_selector('[data-addconc="0"]', "el => Array.from(el.options).map(o => o.value)")
    assert "Pistols" not in conc_opts and "Shotguns" in conc_opts
    assert "New Concentration at 3" in pg.inner_text("#modalBody") and "5 karma" in pg.inner_text("#modalBody")
    pg.select_option('[data-addconc="0"]', "Shotguns")

    # Specializations: only the character's own weapons, each under its own Concentration. The
    # Ares Predator builds on Pistols 4 -> 5 for 5 karma.
    groups = pg.eval_on_selector('[data-addspec="0"]', """el => Object.fromEntries(Array.from(el.querySelectorAll('optgroup'))
        .map(g => [g.label, Array.from(g.querySelectorAll('option')).map(o => o.textContent)]))""")
    assert groups["Pistols"] == ["Ares Predator at 5 — 5 karma"]
    assert groups["Shotguns"] == ["Defiance T-250 at 4 — 4 karma"]   # Shotguns 3 (just bought) + 1
    assert "Rifles" not in groups
    pg.select_option('[data-addspec="0"]', json.dumps(["Pistols", "Ares Predator"], separators=(",", ":")))

    # Raise Firearms 2 -> 3 (6 karma) and Spanish 2 -> 3 (a language: 3 karma).
    pg.locator('[data-raise-skill="0"][data-raise-tier="general"]').click()
    pg.locator('[data-raise-skill="1"][data-raise-tier="general"]').click()
    pg.locator("#modalCommitBtn").click()
    pg.wait_for_timeout(300)

    sent = next(p for p in patches if "skills" in p)
    firearms, spanish = sent["skills"]
    assert firearms["rating"] == 3                                     # raised, never lowered
    assert firearms["concs"] == [{"name": "Pistols", "rating": 4}, {"name": "Shotguns", "rating": 3}]
    assert firearms["specs"] == [{"name": "Ares Predator", "rating": 5, "conc": "Pistols"}]
    assert spanish["rating"] == 3
    assert sent["good_karma"] == 30 - 5 - 5 - 6 - 3
    row = pg.inner_text("#skillList")
    assert "Shotguns" in row and "Ares Predator" in row
    assert errors == [], f"JS errors on the play sheet: {errors}"
    ctx.close()


def test_failed_commit_records_no_karma_and_retry_records_it_once(_browser, _frontend_port):
    """A failed save must not leave its Karma spend on the local advancement record: the modal
    stays open with the reason, and the retry records the spend exactly once (a later builder
    re-edit refunds whatever is recorded, so a doubled entry would refund Karma never spent)."""
    ctx = _browser.new_context()
    ctx.add_init_script("localStorage.clear(); sessionStorage.clear(); localStorage.setItem('sr_admin_token','tok');")
    pg = ctx.new_page()
    errors: list[str] = []
    patches: list[dict] = []
    attempts: list[dict] = []
    inner = _route_for(patches)

    def _route(route):
        req = route.request
        if (req.method == "PATCH" and req.url.split("?")[0].endswith("/characters/7")
                and "skills" in (req.post_data_json or {}) and not attempts):
            attempts.append(req.post_data_json)
            route.fulfill(status=500, json={"detail": "Database is busy"})
        else:
            inner(route)

    pg.on("pageerror", lambda exc: errors.append(str(exc)))
    pg.route("**/*", _route)
    pg.goto(f"http://127.0.0.1:{_frontend_port}/play-sheet.html?id=7")
    pg.wait_for_selector("#skillList .sk-row", timeout=15000)
    pg.locator("#manageSkillsBtn").click()
    pg.wait_for_selector('[data-raise-skill="0"][data-raise-tier="general"]', timeout=5000)
    pg.locator('[data-raise-skill="0"][data-raise-tier="general"]').click()   # Firearms 2 -> 3: 6 karma

    pg.locator("#modalCommitBtn").click()
    pg.wait_for_timeout(300)
    assert attempts and attempts[0]["chargen_state"]["advancement"]["karma"] == {"skill:Firearms": 6}
    assert pg.is_visible("#editOverlay.open"), "a failed save should keep the modal open to retry"
    assert "Database is busy" in pg.inner_text("#modalAlert")

    pg.locator("#modalCommitBtn").click()
    pg.wait_for_timeout(300)
    sent = next(p for p in patches if "skills" in p)
    assert sent["chargen_state"]["advancement"]["karma"] == {"skill:Firearms": 6}   # not 12
    assert sent["good_karma"] == 30 - 6
    assert not pg.is_visible("#editOverlay.open")
    assert errors == [], f"JS errors on the play sheet: {errors}"
    ctx.close()


def test_manage_attributes_costs_the_new_rating_up_to_the_racial_maximum(_browser, _frontend_port):
    """Raising an attribute costs the new rating in Good Karma, and stops at the metatype's
    racial maximum (Human: 6)."""
    ctx = _browser.new_context()
    ctx.add_init_script("localStorage.clear(); sessionStorage.clear(); localStorage.setItem('sr_admin_token','tok');")
    pg = ctx.new_page()
    errors: list[str] = []
    patches: list[dict] = []
    pg.on("pageerror", lambda exc: errors.append(str(exc)))
    pg.route("**/*", _route_for(patches))
    pg.goto(f"http://127.0.0.1:{_frontend_port}/play-sheet.html?id=7")
    pg.wait_for_selector("#skillList .sk-row", timeout=15000)
    pg.locator("#manageAttrsBtn").click()
    pg.wait_for_selector('[data-raise="body"]', timeout=5000)

    label = pg.text_content('[data-raise="body"]')            # raw text (the button is CSS-uppercased)
    assert "Raise to 4" in label and "4 karma" in label
    pg.locator('[data-raise="body"]').click()                 # Body 3 -> 4: 4 karma
    pg.locator('[data-raise="willpower"]').click()            # Willpower 5 -> 6: 6 karma
    # Willpower is now at the Human racial maximum: no raise button, a disabled cap marker.
    assert pg.locator('[data-raise="willpower"]').count() == 0
    assert "Racial max (6)" in pg.text_content("#modalBody")
    pg.locator("#modalCommitBtn").click()
    pg.wait_for_timeout(300)

    sent = next(p for p in patches if "willpower" in p)
    assert sent["body"] == 4 and sent["willpower"] == 6
    assert sent["good_karma"] == 30 - 4 - 6
    assert sent["chargen_state"]["advancement"]["karma"] == {"attr:body": 4, "attr:willpower": 6}
    assert errors == [], f"JS errors on the play sheet: {errors}"
    ctx.close()


def test_manage_identity_archetype_is_a_picker_with_custom_text(_browser, _frontend_port):
    """Same rule as the builder and the GM's Characters editor: an official archetype from the
    list, free text only under "Custom...". A custom archetype reopens as Custom with its text."""
    ctx = _browser.new_context()
    ctx.add_init_script("localStorage.clear(); sessionStorage.clear(); localStorage.setItem('sr_admin_token','tok');")
    pg = ctx.new_page()
    errors: list[str] = []
    patches: list[dict] = []
    pg.on("pageerror", lambda exc: errors.append(str(exc)))
    pg.route("**/*", _route_for(patches))
    pg.goto(f"http://127.0.0.1:{_frontend_port}/play-sheet.html?id=7")
    pg.wait_for_selector("#skillList .sk-row", timeout=15000)

    pg.locator("#manageIdentityBtn").click()
    pg.wait_for_selector("#mgArchetype", timeout=5000)
    opts = pg.eval_on_selector("#mgArchetype", "el => Array.from(el.options).map(o => o.value)")
    assert opts == ["", "Street Samurai", "Decker", "Rigger", "Mage", "Shaman", "Adept", "Custom"]
    assert not pg.is_visible("#mgArchetypeCustom")
    # Race is the metatype, a builder choice: shown, read-only, never sent.
    assert pg.get_attribute("#mgRace", "readonly") is not None
    assert pg.input_value("#mgRace") == "Human"
    pg.select_option("#mgArchetype", "Decker")
    pg.locator("#modalCommitBtn").click()
    pg.wait_for_timeout(300)
    assert patches[-1]["archetype"] == "Decker"
    assert "race" not in patches[-1]

    pg.locator("#manageIdentityBtn").click()
    pg.wait_for_selector("#mgArchetype", timeout=5000)
    assert pg.eval_on_selector("#mgArchetype", "el => el.value") == "Decker"
    pg.select_option("#mgArchetype", "Custom")
    assert pg.is_visible("#mgArchetypeCustom")
    pg.fill("#mgArchetypeCustom", "Bounty Hunter")
    pg.locator("#modalCommitBtn").click()
    pg.wait_for_timeout(300)
    assert patches[-1]["archetype"] == "Bounty Hunter"

    pg.locator("#manageIdentityBtn").click()
    pg.wait_for_selector("#mgArchetype", timeout=5000)
    assert pg.eval_on_selector("#mgArchetype", "el => el.value") == "Custom"
    assert pg.input_value("#mgArchetypeCustom") == "Bounty Hunter"
    assert errors == [], f"JS errors on the play sheet: {errors}"
    ctx.close()


def test_mystic_armor_adds_its_level_to_impact(_browser, _frontend_port):
    """Mystic Armor (GRIM p.34) stacks with worn armor: level 1 over a Lined Coat (4/2) is 4/3,
    shown as its own row so the total adds up."""
    char = {**_CHAR, "magic_type": "Adept", "magic_rating": 6,
            "gear": {"armor": [{"n": "Lined Coat", "equipped": True}]},
            "adept_powers": [{"name": "Mystic Armor", "rated": True, "lvl": 1, "ppEach": 1, "pp": 1}]}
    inner = _route_for([])

    def route(r):
        path = r.request.url.split("?")[0]
        if path.endswith("/characters/7") and r.request.method == "GET":
            r.fulfill(json=char)
        else:
            inner(r)
    ctx = _browser.new_context()
    ctx.add_init_script("localStorage.clear(); sessionStorage.clear(); localStorage.setItem('sr_admin_token','tok');")
    pg = ctx.new_page()
    errors: list[str] = []
    pg.on("pageerror", lambda exc: errors.append(str(exc)))
    pg.route("**/*", route)
    pg.goto(f"http://127.0.0.1:{_frontend_port}/play-sheet.html?id=7")
    pg.wait_for_selector("#skillList .sk-row", timeout=15000)
    assert pg.inner_text("#armorTotal") == "4/3"
    assert "Mystic Armor" in pg.inner_text("#armorList")
    assert errors == [], f"JS errors on the play sheet: {errors}"
    ctx.close()


def test_adept_and_cyber_bonuses_sit_on_top_of_the_base(_browser, _frontend_port):
    """Permanent bonuses are kept apart from the base. Improved Physical Attributes is in the stored
    Strength, and per SR2 p.125 a Karma raise costs the total including it. Reaction/Initiative take
    the greater of cyber and adept power. Improved Ability dice show on the skill and its
    Concentration, a Reflex Recorder on its skill, and none of it changes a skill rating."""
    char = {**_CHAR, "magic_type": "Adept", "magic_rating": 5, "essence": 4.0,
            "quickness": 5, "intelligence": 5, "strength": 6,         # Strength 4 + Improved Physical Attributes 2
            "chargen_state": {"base": {"body": 3, "quickness": 5, "strength": 4, "charisma": 4,
                                       "intelligence": 5, "willpower": 5}},
            "skills": [
                {"name": "Unarmed Combat", "attr": "strength", "group": "combat", "rating": 5,
                 "concs": [{"name": "Boxing", "rating": 7}], "specs": []},
                {"name": "Stealth", "attr": "quickness", "group": "physical", "rating": 3, "concs": [], "specs": []},
            ],
            "gear": {"cyber": [{"n": "Wired Reflexes", "rating": 1, "modsPer": {"reaction": 2, "initDice": 1}}],
                     "bio": [{"n": "Reflex Recorder (General)", "skill": "Stealth"}]},
            "adept_powers": [
                {"name": "Improved Physical Attributes", "attr": "strength", "rated": True, "lvl": 2},
                {"name": "Increased Reaction", "rated": True, "lvl": 3},       # beats Wired Reflexes' +2
                {"name": "Increased Reflexes", "rated": True, "lvl": 2},       # beats Wired Reflexes' +1D6
                {"name": "Improved Ability", "skill": "Unarmed Combat", "rated": True, "lvl": 1},
            ]}
    patches: list[dict] = []
    inner = _route_for(patches)

    def route(r):
        path = r.request.url.split("?")[0]
        if path.endswith("/characters/7") and r.request.method == "GET":
            r.fulfill(json=char)
        elif path.endswith("/characters/7") and r.request.method == "PATCH":
            patches.append(r.request.post_data_json)
            r.fulfill(json={**char, **r.request.post_data_json})
        else:
            inner(r)
    ctx = _browser.new_context()
    ctx.add_init_script("localStorage.clear(); sessionStorage.clear(); localStorage.setItem('sr_admin_token','tok');")
    pg = ctx.new_page()
    errors: list[str] = []
    pg.on("pageerror", lambda exc: errors.append(str(exc)))
    pg.route("**/*", route)
    pg.goto(f"http://127.0.0.1:{_frontend_port}/play-sheet.html?id=7")
    pg.wait_for_selector("#skillList .sk-row", timeout=15000)

    assert pg.inner_text("#atS") == "6"
    assert pg.inner_text("#dvReaction") == "8"                   # (5+5)/2 + max(2, 3)
    assert pg.inner_text("#dvInit") == "3D6"                     # 1 + max(1, 2)
    unarmed = pg.inner_text('#skillList .sk-row:has-text("Unarmed Combat")')
    assert unarmed.count("+1 (Improved Ability)") == 2           # general skill and Boxing
    assert "5" in unarmed and "7" in unarmed                     # ratings stay the base
    assert "+1 (Reflex Recorder)" in pg.inner_text('#skillList .sk-row:has-text("Stealth")')

    pg.locator("#manageAttrsBtn").click()
    pg.wait_for_selector('[data-raise="strength"]', timeout=5000)
    label = pg.text_content('[data-raise="strength"]')
    assert "Raise to 5" in label and "7 karma" in label          # natural 5 + 2 magical = 7
    pg.locator('[data-raise="strength"]').click()
    pg.locator("#modalCommitBtn").click()
    pg.wait_for_timeout(300)
    sent = next(p for p in patches if "strength" in p)
    assert sent["strength"] == 7 and sent["good_karma"] == 30 - 7
    # The stub serves no stored build, so the base was backed out of the stored total
    # (6 - Improved Physical Attributes 2 = 4) and written back raised.
    assert sent["chargen_state"]["base"]["strength"] == 5
    assert errors == [], f"JS errors on the play sheet: {errors}"
    ctx.close()


def test_spell_needing_a_fetish_and_lodge_rating(_browser, _frontend_port):
    """A spell marked as needing a fetish shows whether a fetish of its category is owned; a fetish
    bought on the sheet asks nothing (its category is in its name); the toggle lives in Manage
    Magic. A Medicine Lodge lists as "Medicine Lodge 3"."""
    char = {**_CHAR, "magic_type": "Full Mage", "tradition": "Shamanic", "magic_rating": 6, "nuyen": 1000,
            "spells": [{"name": "Stunbolt", "cat": "combat", "force": 4, "fetish": True},
                       {"name": "Heal", "cat": "health", "force": 3, "fetish": True},
                       {"name": "Detect Life", "cat": "detection", "force": 2}],
            "gear": {"gear": [
                {"n": "Expendable Fetish (Combat)", "sub": "Fetish", "cost": 20, "spellCat": "combat"},
                {"n": "Medicine Lodge", "sub": "Lodge", "rated": True, "rating": 3, "maxRating": 10,
                 "costTbl": [500 * r for r in range(1, 11)]},
            ]}}
    patches: list[dict] = []
    inner = _route_for(patches)

    def route(r):
        path = r.request.url.split("?")[0]
        if path.endswith("/characters/7") and r.request.method == "GET":
            r.fulfill(json=char)
        elif path.endswith("/characters/7") and r.request.method == "PATCH":
            patches.append(r.request.post_data_json)
            r.fulfill(json={**char, **r.request.post_data_json})
        else:
            inner(r)
    ctx = _browser.new_context()
    ctx.add_init_script("localStorage.clear(); sessionStorage.clear(); localStorage.setItem('sr_admin_token','tok');")
    pg = ctx.new_page()
    errors: list[str] = []
    pg.on("pageerror", lambda exc: errors.append(str(exc)))
    pg.route("**/*", route)
    pg.goto(f"http://127.0.0.1:{_frontend_port}/play-sheet.html?id=7")
    pg.wait_for_selector("#spellsTbl tbody tr", timeout=15000)

    fetish_cell = lambda spell: pg.inner_text(f'#spellsTbl tbody tr:has-text("{spell}") td:nth-child(6)')
    assert fetish_cell("Stunbolt") == "Needed"                   # a Combat fetish is owned
    assert "none owned" in fetish_cell("Heal")                    # no Healing fetish
    assert fetish_cell("Detect Life") == "—"
    assert "Medicine Lodge 3" in pg.inner_text("#gearList")

    # Buying a fetish needs no prompt: its category is part of the item.
    pg.locator("#manageGearBtn").click()
    pg.locator('[data-buy-shortcut="gear"]').click()
    pg.locator('[data-pick="Reusable Fetish (Healing)"]').click()
    pg.locator("#gcBuy").click()
    pg.wait_for_timeout(400)
    sent = next(p for p in patches if "gear" in p)
    assert sent["gear"]["gear"][-1]["spellCat"] == "health"
    pg.locator("#modalCancelBtn").click()
    assert fetish_cell("Heal") == "Needed"

    # Manage Magic can make a spell need a fetish (after a confirm), but never undo it.
    pg.locator("#manageMagicBtn").click()
    assert pg.locator('[data-spellfetish="0"]').count() == 0     # Stunbolt already needs one: no control
    pg.locator('[data-spellfetish="2"]').click()                  # Detect Life
    pg.locator("#_sharedConfirmOk").click()
    pg.wait_for_timeout(300)
    spells = next(p for p in reversed(patches) if "spells" in p)["spells"]
    assert [s.get("fetish", False) for s in spells] == [True, True, True]
    assert errors == [], f"JS errors on the play sheet: {errors}"
    ctx.close()


def _sheet(_browser, _frontend_port, char, patches, fail_powers=False):
    inner = _route_for(patches)

    def route(r):
        path = r.request.url.split("?")[0]
        if fail_powers and path.endswith("/catalog/adept_powers"):
            r.fulfill(status=500, json={"detail": "down"})
        elif path.endswith("/characters/7") and r.request.method == "GET":
            r.fulfill(json=char)
        elif path.endswith("/characters/7") and r.request.method == "PATCH":
            patches.append(r.request.post_data_json)
            r.fulfill(json={**char, **r.request.post_data_json})
        else:
            inner(r)
    ctx = _browser.new_context()
    ctx.add_init_script("localStorage.clear(); sessionStorage.clear(); localStorage.setItem('sr_admin_token','tok');")
    pg = ctx.new_page()
    errors: list[str] = []
    pg.on("pageerror", lambda exc: errors.append(str(exc)))
    pg.route("**/*", route)
    pg.goto(f"http://127.0.0.1:{_frontend_port}/play-sheet.html?id=7")
    pg.wait_for_selector("#skillList .sk-row", timeout=15000)
    return ctx, pg, errors


def test_attribute_save_refused_without_the_power_list(_browser, _frontend_port):
    """If the adept power list fails to load, an adept's attribute raise is refused rather than saved
    without Improved Physical Attributes."""
    char = {**_CHAR, "magic_type": "Adept", "magic_rating": 6, "strength": 6,
            "adept_powers": [{"name": "Improved Physical Attributes", "attr": "strength", "rated": True, "lvl": 2}]}
    patches: list[dict] = []
    ctx, pg, errors = _sheet(_browser, _frontend_port, char, patches, fail_powers=True)
    pg.locator("#manageAttrsBtn").click()
    pg.locator('[data-raise="body"]').click()
    pg.locator("#modalCommitBtn").click()
    pg.wait_for_timeout(300)
    assert not any("body" in p for p in patches)
    assert "did not load" in pg.inner_text("#modalAlert")
    assert errors == [], f"JS errors: {errors}"
    ctx.close()


def test_rigged_reaction_gets_only_the_vcr(_browser, _frontend_port):
    """Rigged Reaction is the base (Q+I)/2 -- attributes as they stand, Muscle Replacement's +1
    Quickness included -- plus only the VCR: Wired Reflexes' Reaction counts for the physical line only."""
    char = {**_CHAR, "quickness": 5, "intelligence": 5,
            "chargen_state": {"base": {"body": 3, "quickness": 4, "strength": 3, "charisma": 4,
                                       "intelligence": 5, "willpower": 5}},
            "gear": {"cyber": [{"n": "Vehicle Control Rig", "rating": 1, "modsPer": {"reaction": 2, "initDice": 1}},
                               {"n": "Wired Reflexes", "rating": 1, "modsPer": {"reaction": 2, "initDice": 1}},
                               {"n": "Muscle Replacement", "rating": 1, "modsPer": {"quickness": 1, "strength": 1}}]}}
    ctx, pg, errors = _sheet(_browser, _frontend_port, char, [])
    assert pg.inner_text("#dvReaction") == "7 / 7"               # (5+5)/2 + Wired 2 | (5+5)/2 + VCR 2
    assert pg.inner_text("#dvInit") == "2D6 / 2D6"               # 1 + Wired 1 | 1 + VCR 1
    assert errors == [], f"JS errors: {errors}"
    ctx.close()


def test_add_karma_is_sent_once_and_sheet_writes_carry_the_version(_browser, _frontend_port):
    """A double-click (or Enter then a click) on Add must award once; every sheet PATCH sends the
    version it was computed from, so the server can refuse one built on a stale copy."""
    import time

    ctx = _browser.new_context()
    ctx.add_init_script("localStorage.clear(); sessionStorage.clear(); localStorage.setItem('sr_admin_token','tok');")
    pg = ctx.new_page()
    errors: list[str] = []
    patches: list[dict] = []
    awards: list[dict] = []
    inner = _route_for(patches)
    char = {**_CHAR, "version": 3}

    def route(r):
        path = r.request.url.split("?")[0]
        if path.endswith("/characters/7/award-karma"):
            awards.append(r.request.post_data_json)
            time.sleep(0.3)                      # still in flight when the second click lands
            r.fulfill(json={**char, "good_karma": 35, "version": 4})
        elif path.endswith("/characters/7") and r.request.method == "GET":
            r.fulfill(json=char)
        else:
            inner(r)

    pg.on("pageerror", lambda exc: errors.append(str(exc)))
    pg.route("**/*", route)
    pg.goto(f"http://127.0.0.1:{_frontend_port}/play-sheet.html?id=7")
    pg.wait_for_selector("#skillList .sk-row", timeout=15000)
    pg.locator("#addKarmaBtn").click()
    pg.wait_for_selector("#addKarmaPoints", timeout=5000)
    pg.fill("#addKarmaPoints", "5")
    pg.locator("#modalCommitBtn").dblclick()
    pg.wait_for_selector("#goodKarmaDisplay:has-text('35')", timeout=5000)
    assert awards == [{"karma": 5}]

    # The next sheet write carries the version the award returned.
    pg.locator("#manageSkillsBtn").click()
    pg.wait_for_selector('[data-raise-skill="1"][data-raise-tier="general"]', timeout=5000)
    pg.locator('[data-raise-skill="1"][data-raise-tier="general"]').click()
    pg.locator("#modalCommitBtn").click()
    pg.wait_for_function("() => !document.querySelector('#modalCommitBtn').disabled", timeout=5000)
    pg.wait_for_timeout(200)
    # Any write made at load carries the loaded version (3); the raise carries the award's (4).
    assert all(p.get("expected_version") in (3, 4) for p in patches)
    assert next(p for p in patches if "skills" in p)["expected_version"] == 4
    assert errors == [], f"JS errors on the play sheet: {errors}"
    ctx.close()
