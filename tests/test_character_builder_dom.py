"""Headless-browser smoke test for the SR2 character builder (Playwright).

Loads frontend/character-builder.html with /catalog/* stubbed from the real catalog
data and asserts the wizard boots, walks every step, buys gear, and commits -- with
zero uncaught JS errors. Skipped cleanly when Playwright or a system Chromium
(Edge/Chrome) is unavailable, so CI/Docker without a browser stays green.
"""
from __future__ import annotations

import functools
import http.server
import re
import socketserver
import threading

import pytest

from app.data import catalog as cat

try:
    from playwright.sync_api import sync_playwright
except Exception:  # noqa: BLE001 -- playwright optional
    sync_playwright = None

pytestmark = pytest.mark.skipif(sync_playwright is None, reason="playwright not installed")


@pytest.fixture(scope="module")
def _frontend_port():
    handler_cls = type(
        "_QuietHandler",
        (http.server.SimpleHTTPRequestHandler,),
        {"log_message": lambda *a, **k: None},
    )
    srv = socketserver.TCPServer(
        ("127.0.0.1", 0), functools.partial(handler_cls, directory="frontend")
    )
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield srv.server_address[1]
    finally:
        srv.shutdown()


@pytest.fixture(scope="module")
def _browser():
    with sync_playwright() as p:
        browser = None
        for candidate in ("msedge", "chrome"):
            try:
                browser = p.chromium.launch(channel=candidate, headless=True)
                break
            except Exception:  # noqa: BLE001 -- try the next system browser
                continue
        if browser is None:
            pytest.skip("no system Chromium (Edge/Chrome) available for Playwright")
        try:
            yield browser
        finally:
            browser.close()


def _route(route):
    url = route.request.url
    path = url.split("?")[0]
    # Never intercept static assets (matrix-programs.js etc. would otherwise match "/matrix").
    if path.endswith((".js", ".css", ".html")) or "/fonts/" in path:
        route.continue_()
        return
    if "/auth/verify" in url:
        route.fulfill(json={"is_admin": True, "is_user": False, "is_default_password": False})
    elif "/catalog/rules" in url:
        route.fulfill(json=cat.get_rules())
    elif "/catalog/books" in url:
        if route.request.method == "PUT":
            enabled = (route.request.post_data_json or {}).get("enabled", [])
        else:
            enabled = ["SSC", "CYB"]
        official = [
            {"code": "SSC", "name": "Street Samurai Catalog", "enabled": "SSC" in enabled},
            {"code": "SHADOW", "name": "Shadowtech", "enabled": "SHADOW" in enabled},
            {"code": "CYB", "name": "Cybertechnology", "enabled": "CYB" in enabled},
            {"code": "RIG2", "name": "Rigger 2", "enabled": "RIG2" in enabled},
        ]
        route.fulfill(json={"enabled": enabled,
                            "core": {"code": "SR2", "name": "Shadowrun, Second Edition"},
                            "official": official})
    elif "/catalog/skill-specs" in url:
        if route.request.method == "PUT":
            specs = (route.request.post_data_json or {}).get("specs", {})
            route.fulfill(json={"specs": specs})
        else:
            skills = [
                {"n": s.get("n"), "attr": s.get("attr"), "group": s.get("group"), "conc": s.get("conc", [])}
                for s in cat.get_rules().get("skills", [])
            ]
            route.fulfill(json={"skills": skills, "specs": {}})
    elif "/catalog/" in url:
        name = url.split("/catalog/")[1].split("?")[0].strip("/")
        items = cat.get_catalog(name) if name in cat.ITEM_CATALOGS else []
        route.fulfill(json={"catalog": name, "count": len(items), "items": items})
    elif "deck-builder-state" in url:
        route.fulfill(json={"state": {"chargen": {"spent": 50000}}})
    elif "finalize-dossier" in url or "dossier-draft" in url:
        body = route.request.post_data_json or {}
        route.fulfill(json={
            "id": 5, "name": body.get("name", "Draftrunner"), "is_pc": True, "is_claimed": True,
            "organization_name": None,
            "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z",
        })
    elif "/characters/dossier" in url:
        body = route.request.post_data_json or {}
        route.fulfill(
            status=201,
            json={
                "id": 1, "name": body.get("name", "Runner"), "is_pc": True, "is_claimed": True,
                "organization_name": None,
                "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z",
            },
        )
    elif any(m in url for m in ("/characters", "/runs", "/matrix", "/rtgs",
                                "/organizations", "/locations", "/contacts", "/reputation")):
        route.fulfill(json=[])
    else:
        route.continue_()


@pytest.fixture(scope="module")
def page_and_errors(_browser, _frontend_port):
    ctx = _browser.new_context()
    ctx.add_init_script("localStorage.setItem('sr_admin_token','tok'); localStorage.removeItem('sr2_dossier_v1'); sessionStorage.clear();")
    pg = ctx.new_page()
    errors: list[str] = []
    pg.on("pageerror", lambda exc: errors.append(str(exc)))
    pg.route("**/*", _route)
    pg.goto(f"http://127.0.0.1:{_frontend_port}/character-builder.html")
    pg.wait_for_selector("#cbxNewRunner", timeout=15000)   # landing page
    pg.locator("#cbxNewRunner").click()                     # enter the wizard
    pg.wait_for_selector(".cbx-priogrid", timeout=15000)
    return pg, errors


def test_builder_boots_without_errors(page_and_errors):
    page, errors = page_and_errors
    assert errors == [], f"JS errors on boot: {errors}"
    assert page.locator(".wstep-dot").count() == 9


def test_builder_walks_all_steps_buys_gear_and_commits(page_and_errors):
    page, errors = page_and_errors

    # Apply the first quick-start kit -> fills priorities/attributes/skills/gear in one shot.
    page.locator("[data-kit]").first.click()
    page.wait_for_timeout(80)

    # Walk every step via the rail; each must render a non-empty body.
    for i in range(9):
        page.locator(f'.wstep-dot[data-step="{i}"]').click()
        page.wait_for_timeout(60)
        assert page.locator("#cbxStepBody").inner_text().strip() != ""

    # Add a Computer skill (exercises the skill picker; a common decker prerequisite).
    page.locator('.wstep-dot[data-step="4"]').click()
    page.wait_for_timeout(60)
    add_comp = page.locator('[data-addskill="Computer"]').first
    if add_comp.count():
        add_comp.click()
        page.wait_for_timeout(60)

    # Required-concentration skills (e.g. Etiquette from the kit) now start with NO concentration
    # and flag the row red, blocking commit until chosen. Pick the first real option for each.
    for _ in range(6):
        row = page.locator('.cbx-skillrow--needs').first
        if row.count() == 0:
            break
        sel = row.locator('[data-conc]').first
        val = sel.evaluate("el => (Array.from(el.options).find(o => o.value) || {}).value || ''")
        if not val:
            break
        sel.select_option(val)
        page.wait_for_timeout(50)

    # A kit lands exactly at the skill budget, so trim one point to fit the added Computer skill
    # (commit now blocks over-budget builds).
    dec = page.locator('[data-skill="0"][data-d="-1"]').first
    if dec.count():
        dec.click()
        page.wait_for_timeout(60)

    # Asset Manifest: weapons/armor/cyber/bio/gear/matrix/vehicles now buy through the shared
    # gear-picker.js component (#cbxGearPicker) -- same one play-sheet.html's Buy Gear modal uses.
    # The deckware Programs picker isn't a catalog item, so it still renders as its own panel below.
    page.locator('.wstep-dot[data-step="5"]').click()
    page.wait_for_timeout(60)
    page.wait_for_selector("#cbxGearPicker .gc-grid", timeout=15000)

    # Expand a program row (Sleaze) and add it to the loadout, then confirm the loadout row appears.
    page.locator('[data-proginspect="sleaze"]').click()
    page.wait_for_timeout(60)
    page.locator('[data-progadd="sleaze"]').click()
    page.wait_for_timeout(60)
    assert page.locator("[data-progdel]").count() >= 1

    picker = page.locator("#cbxGearPicker")
    picker.locator('[data-cat="bioware"]').click()
    page.wait_for_timeout(60)
    bio_row = picker.locator("#gcList [data-pick]").first
    if bio_row.count():
        bio_row.click()
        page.wait_for_timeout(60)
        buy = picker.locator("#gcBuy")
        if buy.count():
            buy.click()
            page.wait_for_timeout(60)

    # Cyberware: buy an item, then confirm the owned line's grade selector (Loadout column) still
    # lets you switch it to Alpha post-purchase (SSC is enabled in the stub).
    picker.locator('[data-cat="cyberware"]').click()
    page.wait_for_timeout(60)
    cyber_row = picker.locator("#gcList [data-pick]").first
    if cyber_row.count():
        cyber_row.click()
        page.wait_for_timeout(60)
        cyber_buy = picker.locator("#gcBuy")
        if cyber_buy.count():
            cyber_buy.click()
            page.wait_for_timeout(60)
            grade_sel = page.locator(".cbx-owned-wrap [data-cybergrade]").first
            assert grade_sel.count() == 1
            grade_sel.select_option("Alpha")
            page.wait_for_timeout(60)

    # Finish is blocked until the two starting contacts are picked (SR2 p.43): the Compliance
    # meter shows 0 / 2, the summary warns with a link to the Contacts step, and commit refuses.
    assert "0 / 2" in page.locator(".cbx-meter", has_text="Starting contacts").inner_text()
    page.locator('.wstep-dot[data-step="8"]').click()
    page.wait_for_timeout(60)
    page.fill('[data-id="handle"]', "Testrunner")
    page.locator("#cbxSubmit").click()
    page.wait_for_timeout(150)
    assert "Pick your 2 contacts" in page.locator("#cbxSubmitStatus").inner_text()

    # The Contacts step: two free Contact rows; the note shows until both have a handle and
    # archetype. Upgrading one to a Buddy costs 10,000 and a second Buddy can't be picked.
    page.locator("#cbxGoContacts").click()
    page.wait_for_timeout(60)
    assert "CONTACTS" in page.locator("#cbxStepBody h3").inner_text().upper()
    assert [page.locator(f'[data-ctype="{i}"]').input_value() for i in (0, 1)] == ["Contact", "Contact"]
    assert page.locator("#cbxContactNote").is_visible()
    contact_costs = lambda: page.locator(".cbx-line:has([data-cname]) .cbx-line__f").all_inner_texts()
    assert contact_costs() == ["", ""]
    page.select_option('[data-ctype="1"]', "Buddy")
    page.wait_for_timeout(40)
    assert contact_costs()[0] == "" and "10,000" in contact_costs()[1]
    assert page.locator('[data-ctype="0"] option[value="Buddy"]').is_disabled()
    for i, (handle, arch) in enumerate((("Fixer Joe", "Fixer"), ("Doc Wagon", "Street Doc"))):
        page.select_option(f'[data-carch="{i}"]', arch)
        page.wait_for_timeout(40)
        page.fill(f'[data-cname="{i}"]', handle)
    assert not page.locator("#cbxContactNote").is_visible()
    assert "2 / 2" in page.locator(".cbx-meter", has_text="Starting contacts").inner_text()
    # The Buddy filled one of the free slots, so another Contact costs 5,000.
    page.locator("#cbxAddContact").click()
    page.wait_for_timeout(40)
    assert contact_costs()[0] == "" and "5,000" in contact_costs()[2]
    page.locator('[data-delcontact="2"]').click()
    page.wait_for_timeout(40)

    # Step 8, Cash on Hand: the 3D6 x 1,000 starting cash (SR2 p.46) must be settled before
    # committing. The summary warns with a link here; taking the average adds 10,500.
    page.locator('.wstep-dot[data-step="8"]').click()
    page.wait_for_timeout(60)
    page.locator("#cbxSubmit").click()
    page.wait_for_timeout(100)
    assert "3D6" in page.locator("#cbxSubmitStatus").inner_text()
    page.locator("#cbxGoCash").click()
    page.wait_for_timeout(60)
    assert "CASH ON HAND" in page.locator("#cbxStepBody h3").inner_text().upper()
    assert page.locator(".cbx-cashcard").count() == 3
    money_of = lambda sel: int("".join(ch for ch in page.locator(sel).inner_text() if ch.isdigit()))
    before = money_of("#cbxStartCash")
    page.locator('[data-cashmode="average"]').click()
    page.wait_for_timeout(60)
    assert money_of("#cbxStartCash") == before + 10500

    page.locator('.wstep-dot[data-step="8"]').click()
    page.wait_for_timeout(60)
    promotes: list[str] = []
    # A draft is created on the same /characters/dossier endpoint (is_draft true); only count promotions.
    page.on("request", lambda r: promotes.append(r.url)
            if r.method == "POST" and ("finalize-dossier" in r.url or r.url.endswith("/characters/dossier"))
            and not (r.post_data_json or {}).get("is_draft") else None)

    # Saving a draft (top bar, which stays in the wizard) promotes nothing; the later promote
    # then finalizes that draft.
    assert page.locator("#cbxSubmit").inner_text().upper() == "PROMOTE TO WORLD"
    page.locator("#cbxSaveServer").click()
    page.wait_for_timeout(200)
    assert "saved" in page.locator("#cbxSaveLabel").inner_text()

    # Promote asks first; cancelling sends nothing.
    page.locator("#cbxSubmit").click()
    page.wait_for_selector("#_sharedConfirmOk", state="visible")
    assert "Promote Testrunner to the world?" in page.locator("#_sharedConfirmMsg").inner_text()
    page.locator("#_sharedConfirmCancel").click()
    page.wait_for_timeout(100)
    assert promotes == []

    page.locator("#cbxSubmit").click()
    page.wait_for_selector("#_sharedConfirmOk", state="visible")
    page.locator("#_sharedConfirmOk").click()
    page.wait_for_timeout(150)

    assert "Promoted to the world" in page.locator("#cbxSubmitStatus").inner_text()
    assert len(promotes) == 1 and "finalize-dossier" in promotes[0], promotes
    assert errors == [], f"JS errors during walkthrough: {errors}"


def test_save_as_draft_returns_to_intake(_browser, _frontend_port):
    ctx = _browser.new_context()
    ctx.add_init_script("localStorage.setItem('sr_admin_token','tok'); localStorage.removeItem('sr2_dossier_v1'); sessionStorage.clear();")
    pg = ctx.new_page()
    errors: list[str] = []
    pg.on("pageerror", lambda exc: errors.append(str(exc)))
    pg.route("**/*", _route)
    pg.goto(f"http://127.0.0.1:{_frontend_port}/character-builder.html")
    pg.wait_for_selector("#cbxNewRunner", timeout=15000)
    pg.locator("#cbxNewRunner").click()
    pg.wait_for_selector(".cbx-priogrid", timeout=15000)
    pg.locator('.wstep-dot[data-step="8"]').click()
    pg.wait_for_timeout(60)
    pg.fill('[data-id="handle"]', "Draftie")
    pg.locator("#cbxSaveDraft").click()
    pg.wait_for_selector("#cbxNewRunner", state="visible", timeout=5000)
    assert not pg.locator(".md3-panes").is_visible()
    assert "Saved Draftie as draft #1" in pg.inner_text("#cbxModeBanner")
    assert pg.url.endswith("/character-builder.html")
    # A new runner from there starts without the banner.
    pg.locator("#cbxNewRunner").click()
    pg.wait_for_timeout(60)
    assert pg.inner_text("#cbxModeBanner").strip() == ""
    assert errors == [], f"JS errors: {errors}"
    ctx.close()


# An existing PC returned by GET /characters/{id} for the convert path.
_CONVERT_CHAR = {
    "id": 7, "name": "Old Runner", "is_pc": True, "race": "Elf",
    "body": 3, "quickness": 5, "strength": 2, "charisma": 6, "intelligence": 6, "willpower": 5,
    "essence": 6.0, "body_index": 0.0, "magic_rating": 0, "magic_type": None,
    "priorities": {"race": "A", "magic": "E", "attributes": "B", "skills": "C", "resources": "D"},
    # Stored split: 3 Skill Points with a Pistols Concentration (general 2, Pistols 4).
    "skills": [{"name": "Firearms", "attr": "quickness", "group": "active", "rating": 2,
                "concs": [{"name": "Pistols", "rating": 4}], "specs": []},
               {"name": "Bike", "attr": "reaction", "group": "vehicle", "rating": 1,
                "concs": [{"name": "Two-wheeler", "rating": 3}],
                "specs": [{"name": "Honda Viking", "rating": 5, "conc": "Two-wheeler"}]}],
    "spells": [], "adept_powers": [], "gear": {},
    "lifestyle_level": 2, "lifestyle_permanent": False,
    "gender": "M", "age": 30, "description": "Veteran shadowrunner.",
}


def _convert_route(route):
    url = route.request.url
    path = url.split("?")[0]
    if "/auth/verify" in url:
        route.fulfill(json={"is_admin": True, "is_user": False, "is_default_password": False})
    elif "/catalog/rules" in url:
        route.fulfill(json=cat.get_rules())
    elif "/catalog/books" in url:
        route.fulfill(json={"enabled": ["SSC", "CYB"], "core": {"code": "SR2", "name": "SR2"},
                            "official": []})
    elif "/catalog/" in url:
        name = url.split("/catalog/")[1].split("?")[0].strip("/")
        items = cat.get_catalog(name) if name in cat.ITEM_CATALOGS else []
        route.fulfill(json={"catalog": name, "count": len(items), "items": items})
    elif "/characters/drafts" in url:
        route.fulfill(json=[])
    elif "deck-builder-state" in url:
        route.fulfill(json={"state": {}})
    elif "convert-dossier" in url:
        body = route.request.post_data_json or {}
        route.fulfill(json={"id": 7, "name": body.get("name", "Old Runner"), "is_pc": True, "is_claimed": True,
                            "organization_name": None,
                            "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z"})
    elif "/contacts" in url:
        route.fulfill(json=[{"name": "Fixer Joe", "profession": "Fixer", "contact_type": "Contact", "loyalty": 1},
                            {"name": "Doc Wagon", "profession": "Street Doc", "contact_type": "Contact", "loyalty": 1}])
    elif re.search(r"/characters/\d+$", path):
        route.fulfill(json=_CONVERT_CHAR)
    elif "/characters" in url:
        route.fulfill(json=[])
    else:
        route.continue_()


def test_builder_convert_hydrates_and_posts_convert_dossier(_browser, _frontend_port):
    ctx = _browser.new_context()
    ctx.add_init_script("localStorage.clear(); sessionStorage.clear(); localStorage.setItem('sr_admin_token','tok');")
    pg = ctx.new_page()
    errors: list[str] = []
    posts: list[str] = []
    bodies: dict[str, dict] = {}
    pg.on("pageerror", lambda exc: errors.append(str(exc)))
    pg.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)
    pg.on("request", lambda r: bodies.__setitem__(r.url, r.post_data_json) if r.method == "POST" else None)
    pg.route("**/*", _convert_route)

    pg.goto(f"http://127.0.0.1:{_frontend_port}/character-builder.html?convert=7")
    pg.wait_for_selector(".cbx-priogrid", timeout=15000)
    pg.wait_for_timeout(200)

    # Convert mode banner is shown, and the char's priorities hydrated (all five set -> committable).
    assert "Converting" in pg.inner_text("#cbxModeBanner")
    # Commit -> should POST to the convert-dossier endpoint and report "Converted".
    pg.locator('.wstep-dot[data-step="7"]').click()     # Cash on Hand
    pg.wait_for_timeout(80)
    pg.locator('[data-cashmode="average"]').click()
    pg.wait_for_timeout(40)
    pg.locator('.wstep-dot[data-step="8"]').click()
    pg.wait_for_timeout(80)
    pg.locator("#cbxSubmit").click()
    pg.wait_for_timeout(200)

    assert any("/characters/7/convert-dossier" in u for u in posts), pg.inner_text("#cbxSubmitStatus")
    # The stored split comes back into the builder as 3 points + Pistols, and is re-split on commit.
    sent = next(b for u, b in bodies.items() if "convert-dossier" in u)
    assert sent["skills"] == _CONVERT_CHAR["skills"]
    assert "Converted" in pg.locator("#cbxSubmitStatus").inner_text()
    assert errors == [], f"JS errors during convert: {errors}"
    ctx.close()


def test_builder_skills_grouping_required_conc_and_na_spec(_browser, _frontend_port):
    ctx = _browser.new_context()
    ctx.add_init_script("localStorage.clear(); sessionStorage.clear(); localStorage.setItem('sr_admin_token','tok');")
    pg = ctx.new_page()
    errors: list[str] = []
    pg.on("pageerror", lambda exc: errors.append(str(exc)))
    pg.route("**/*", _route)
    pg.goto(f"http://127.0.0.1:{_frontend_port}/character-builder.html")
    pg.wait_for_selector("#cbxNewRunner", timeout=15000)
    pg.locator("#cbxNewRunner").click()
    pg.wait_for_selector(".cbx-priogrid", timeout=15000)

    # Skills step: the picker is group cards, including a Build/Repair card.
    pg.locator('.wstep-dot[data-step="4"]').click()
    pg.wait_for_timeout(100)
    assert pg.locator(".cbx-skillcard__h", has_text="Build/Repair").count() >= 1
    assert pg.locator('[data-addskill="Computer B/R"]').count() == 1

    # Etiquette: required concentration with NO default -- the player must choose. It shows a
    # "-- choose --" placeholder, starts empty, and flags the row red until a pick is made.
    pg.locator('[data-addskill="Etiquette"]').first.click()
    pg.wait_for_timeout(80)
    assert pg.locator(".cbx-skillrow").count() >= 1  # chosen skill renders on one row
    has_placeholder = pg.eval_on_selector('[data-conc="0"]', "el => Array.from(el.options).some(o => o.value === '')")
    assert has_placeholder is True                    # required + unset -> placeholder option present
    conc_val = pg.eval_on_selector('[data-conc="0"]', "el => el.value")
    assert conc_val == ""                             # no auto-default; awaiting a choice
    assert pg.locator(".cbx-skillrow--needs").count() >= 1   # row flagged red
    assert pg.locator(".cbx-narrowsel:disabled").count() >= 1  # specialization N/A disabled
    # Pick a concentration -> the red flag clears.
    first_conc = pg.eval_on_selector('[data-conc="0"]', "el => (Array.from(el.options).find(o => o.value) || {}).value")
    pg.select_option('[data-conc="0"]', first_conc)
    pg.wait_for_timeout(80)
    assert pg.locator(".cbx-skillrow--needs").count() == 0   # choice made -> no longer red
    # Etiquette always concentrates, so it takes the Concentration floor of 2 -- never a general 0.
    assert pg.locator('[data-skill="0"][data-d="-1"] + .cbx-attr__base').inner_text() == "2"
    assert pg.locator('[data-skill="0"][data-d="-1"]').is_disabled()
    assert "Etiquette <strong>1</strong>" in pg.inner_html("#cbx-slabel-0")

    # Firearms: optional concentration (has "(none)"); specialization is gated behind a concentration.
    pg.locator('[data-addskill="Firearms"]').first.click()
    pg.wait_for_timeout(80)
    fire_none = pg.eval_on_selector('[data-conc="1"]', "el => Array.from(el.options).some(o => o.value === '')")
    assert fire_none is True
    assert pg.locator('[data-spec="1"]').count() == 0   # no spec dropdown until a concentration is picked
    # Shotguns (house-added; SR2 p.70 omits it) expands to the catalog's shotguns.
    pg.select_option('[data-conc="1"]', "Shotguns")
    pg.wait_for_timeout(80)
    shotgun_specs = pg.eval_on_selector('[data-spec="1"]', "el => Array.from(el.options).map(o => o.value)")
    assert "Defiance T-250" in shotgun_specs
    pg.select_option('[data-conc="1"]', "Pistols")
    pg.wait_for_timeout(80)
    assert pg.locator('[data-spec="1"]').count() == 1   # weapon specialization dropdown now present

    # The general skill can't drop below 1: a Concentration lifts rating 1 -> 2, a Specialization
    # -> 3, and the minus stepper can't go back under that floor.
    rating = lambda: pg.locator('[data-skill="1"][data-d="-1"] + .cbx-attr__base').inner_text()
    assert rating() == "2"
    assert pg.locator('[data-skill="1"][data-d="-1"]').is_disabled()
    first_spec = pg.eval_on_selector('[data-spec="1"]', "el => (Array.from(el.options).find(o => o.value) || {}).value")
    pg.select_option('[data-spec="1"]', first_spec)
    pg.wait_for_timeout(80)
    assert rating() == "3"
    assert pg.locator('[data-skill="1"][data-d="-1"]').is_disabled()
    assert "Firearms <strong>1</strong>" in pg.inner_html("#cbx-slabel-1")

    assert errors == [], f"JS errors on skills step: {errors}"
    ctx.close()


def test_builder_racial_penalty_sets_attribute_floor(_browser, _frontend_port):
    """SR2 p.45: final attribute can't be below 1, so a Troll's -2 Charisma needs a base of 3."""
    ctx = _browser.new_context()
    ctx.add_init_script("localStorage.clear(); sessionStorage.clear(); localStorage.setItem('sr_admin_token','tok');")
    pg = ctx.new_page()
    errors: list[str] = []
    pg.on("pageerror", lambda exc: errors.append(str(exc)))
    pg.route("**/*", _route)
    pg.goto(f"http://127.0.0.1:{_frontend_port}/character-builder.html")
    pg.wait_for_selector("#cbxNewRunner", timeout=15000)
    pg.locator("#cbxNewRunner").click()
    pg.wait_for_selector(".cbx-priogrid", timeout=15000)

    pg.locator('[data-cat="race"][data-letter="A"]').click()
    pg.locator('.wstep-dot[data-step="1"]').click()
    pg.locator('[data-mt="Troll"]').click()
    pg.locator('.wstep-dot[data-step="2"]').click()
    pg.wait_for_timeout(80)

    base = lambda a: pg.locator(f'[data-attr="{a}"][data-d="-1"] + .cbx-attr__base').inner_text()
    for attr, want in (("charisma", "3"), ("intelligence", "3"), ("quickness", "2"),
                       ("willpower", "2"), ("body", "1")):
        assert base(attr) == want, attr
    assert pg.locator('[data-attr="charisma"][data-d="-1"]').is_disabled()
    assert errors == [], f"JS errors on attributes step: {errors}"
    ctx.close()


def test_sourcebooks_page_toggles_books(_browser, _frontend_port):
    """The GM sourcebook toggle lives on manage-sourcebooks.html (moved off the character
    builder, gated admin-only, and reachable from the Admin Control nav dropdown)."""
    ctx = _browser.new_context()
    ctx.add_init_script("localStorage.clear(); sessionStorage.clear(); localStorage.setItem('sr_admin_token','tok');")
    pg = ctx.new_page()
    errors: list[str] = []
    puts: list[str] = []
    pg.on("pageerror", lambda exc: errors.append(str(exc)))
    pg.on("request", lambda r: puts.append(r.url) if r.method == "PUT" else None)
    pg.route("**/*", _route)
    pg.goto(f"http://127.0.0.1:{_frontend_port}/manage-sourcebooks.html")
    pg.wait_for_selector("#sbMain", state="visible", timeout=15000)

    # A Shadowtech toggle is present (off in the stub).
    shadow = pg.locator('[data-book="SHADOW"]')
    assert shadow.count() == 1
    assert shadow.is_checked() is False

    # Enabling it PUTs the new book set (unlocking bioware / that book's gear).
    shadow.check()
    pg.wait_for_timeout(250)
    assert any(u.endswith("/catalog/books") for u in puts), puts
    assert errors == [], f"JS errors toggling sources: {errors}"
    ctx.close()


def test_tools_nav_group_gates_downtime_and_sourcebooks(_browser, _frontend_port):
    """The Tools dropdown is visible to everyone; Downtime/Sourcebooks inside it are gm-only,
    while Tokens and Combat Reference are not."""
    ctx = _browser.new_context()
    ctx.add_init_script("localStorage.clear(); sessionStorage.clear(); localStorage.setItem('sr_user_token','tok');")
    pg = ctx.new_page()
    errors: list[str] = []
    pg.on("pageerror", lambda exc: errors.append(str(exc)))

    def _player_route(route):
        url = route.request.url
        if "/auth/verify" in url:
            route.fulfill(json={"is_admin": False, "is_user": True, "is_default_password": False})
        else:
            _route(route)

    pg.route("**/*", _player_route)
    pg.goto(f"http://127.0.0.1:{_frontend_port}/manage-sourcebooks.html")
    pg.wait_for_selector(".nav-group--tools", timeout=15000)
    pg.wait_for_selector("#sbNotGm", state="visible", timeout=15000)  # confirms bootstrapAuth finished

    group = pg.locator(".nav-group--tools")
    assert group.count() == 1
    # .nav-group-menu is display:none except on :hover/:focus-within/.open (style.css) -- open it
    # first, otherwise every link is invisible regardless of the gm-only gate and the "should be
    # visible" assertion below can never actually catch a regression.
    group.hover()
    assert group.locator('a[href="manage-tokens.html"]').is_visible()
    assert group.locator('a[href="combat-reference.html"]').is_visible()
    assert not group.locator('a[href="manage-downtime.html"]').is_visible()
    assert not group.locator('a[href="manage-sourcebooks.html"]').is_visible()
    assert errors == [], f"JS errors on Tools nav gate check: {errors}"
    ctx.close()



def test_builder_caps_followers_at_five(_browser, _frontend_port):
    ctx = _browser.new_context()
    ctx.add_init_script("localStorage.clear(); sessionStorage.clear(); localStorage.setItem('sr_admin_token','tok');")
    pg = ctx.new_page()
    errors: list[str] = []
    pg.on("pageerror", lambda exc: errors.append(str(exc)))
    pg.route("**/*", _route)
    pg.goto(f"http://127.0.0.1:{_frontend_port}/character-builder.html")
    pg.wait_for_selector("#cbxNewRunner", timeout=15000)
    pg.locator("#cbxNewRunner").click()
    pg.wait_for_selector(".cbx-priogrid", timeout=15000)
    pg.locator('.wstep-dot[data-step="6"]').click()
    pg.wait_for_timeout(100)

    # Rows 2-7 on top of the two starting contacts; five become Followers (SR2 p.44).
    for _ in range(6):
        pg.locator("#cbxAddContact").click()
        pg.wait_for_timeout(30)
    for i in range(2, 7):
        assert not pg.locator(f'[data-ctype="{i}"] option[value="Follower"]').is_disabled()
        pg.select_option(f'[data-ctype="{i}"]', "Follower")
        pg.wait_for_timeout(30)
    assert pg.locator('[data-ctype="7"] option[value="Follower"]').is_disabled()
    assert not pg.locator('[data-ctype="2"] option[value="Follower"]').is_disabled()  # its own type
    # Each Follower is a different archetype: one taken is greyed out for the others.
    pg.select_option('[data-carch="2"]', "Bodyguard")
    pg.wait_for_timeout(30)
    assert pg.locator('[data-carch="3"] option[value="Bodyguard"]').is_disabled()
    assert not pg.locator('[data-carch="2"] option[value="Bodyguard"]').is_disabled()
    assert errors == [], f"JS errors on the contacts step: {errors}"
    ctx.close()


# -- Resuming drafts: hostile saved state, stale links, failed loads ------------------------------

_HOSTILE_DRAFT = {
    "prio": {"race": "E", "magic": "E", "attributes": "B", "skills": "A", "resources": "C"},
    "identity": {"handle": "Hostile"},
    # Anyone with the draft could write this state: it must never reach the page as markup.
    "cashRoll": {"mode": "roll", "faces": ['<img src=x onerror="window.__xss=1">', 1, 1], "total": "<b>3</b>"},
    "skills": [{"name": "Firearms", "rating": '<img src=x onerror="window.__xss=2">', "concs": [], "specs": []}],
}


def _resume_route(char, state=None, status=200):
    def route(r):
        path = r.request.url.split("?")[0]
        if path.endswith((".js", ".css", ".html")) or "/fonts/" in path:
            r.continue_()
        elif path.endswith("/characters/9/chargen-state"):
            r.fulfill(json={"state": state or {}})
        elif path.endswith("/characters/9"):
            r.fulfill(status=status, json=char if status == 200 else {"detail": "Character not found"})
        else:
            _route(r)
    return route


def _open(_browser, _frontend_port, query, route, local_state=None):
    ctx = _browser.new_context()
    seed = f"localStorage.setItem('sr2_dossier_v1', {local_state!r});" if local_state else ""
    ctx.add_init_script("localStorage.clear(); sessionStorage.clear(); localStorage.setItem('sr_admin_token','tok');" + seed)
    pg = ctx.new_page()
    errors: list[str] = []
    pg.on("pageerror", lambda exc: errors.append(str(exc)))
    pg.route("**/*", route)
    pg.goto(f"http://127.0.0.1:{_frontend_port}/character-builder.html?{query}")
    return ctx, pg, errors


def test_a_resumed_drafts_saved_state_cannot_inject_markup(_browser, _frontend_port):
    char = {"id": 9, "name": "Hostile", "is_pc": True, "is_draft": True}
    ctx, pg, errors = _open(_browser, _frontend_port, "resume=9", _resume_route(char, _HOSTILE_DRAFT))
    pg.wait_for_selector("#cbxModeBanner:has-text('Resuming draft')", timeout=15000)
    for step in (4, 7):
        pg.locator(f'.wstep-dot[data-step="{step}"]').click()
        pg.wait_for_timeout(80)
        assert pg.locator("#cbxStepBody img").count() == 0
    # The bad roll is no roll at all: the three choices are open again.
    assert pg.locator('[data-cashmode="average"]').is_enabled()
    assert pg.evaluate("window.__xss") is None
    assert errors == [], f"JS errors: {errors}"
    ctx.close()


def test_a_failed_resume_starts_clean_at_the_intake_page(_browser, _frontend_port):
    # This browser last had another runner open (a convert of #7): a dead link must not commit to it.
    other = '{"convertId": 7, "identity": {"handle": "Someone Else"}}'
    ctx, pg, errors = _open(_browser, _frontend_port, "resume=9", _resume_route({}, status=404), other)
    pg.wait_for_selector("#cbxNewRunner", state="visible", timeout=15000)
    assert "Could not load character 9" in pg.inner_text("#cbxModeBanner")
    assert pg.url.endswith("/character-builder.html")
    pg.locator("#cbxNewRunner").click()
    pg.wait_for_selector(".cbx-priogrid", timeout=5000)
    assert "Someone Else" not in pg.inner_text("body")
    assert errors == [], f"JS errors: {errors}"
    ctx.close()


def test_a_resume_link_to_a_promoted_runner_opens_it_for_re_editing(_browser, _frontend_port):
    char = {"id": 9, "name": "Done", "is_pc": True, "is_draft": False}
    ctx, pg, _errors = _open(_browser, _frontend_port, "resume=9", _resume_route(char))
    pg.wait_for_url("**/character-builder.html?edit=9", timeout=15000)
    ctx.close()


def test_promote_is_sent_once_and_leaves_no_resume_link(_browser, _frontend_port):
    posts: list[str] = []
    ctx, pg, errors = _open(_browser, _frontend_port, "convert=7", _convert_route)
    pg.on("request", lambda r: posts.append(r.url) if r.method == "POST" and "convert-dossier" in r.url else None)
    pg.wait_for_selector(".cbx-priogrid", timeout=15000)
    pg.locator('.wstep-dot[data-step="7"]').click()
    pg.wait_for_timeout(80)
    pg.locator('[data-cashmode="average"]').click()
    pg.locator('.wstep-dot[data-step="8"]').click()
    pg.wait_for_timeout(80)
    pg.locator("#cbxSubmit").dblclick()
    pg.wait_for_selector("#cbxSubmitStatus:has-text('Converted')", timeout=5000)
    assert len(posts) == 1
    assert not pg.locator("#cbxSubmit").is_visible()          # nothing left to send again
    pg.locator('.wstep-dot[data-step="8"]').click()           # re-rendering the step keeps it hidden
    pg.wait_for_timeout(80)
    assert not pg.locator("#cbxSubmit").is_visible()
    assert pg.url.endswith("/character-builder.html")
    assert errors == [], f"JS errors: {errors}"
    ctx.close()
