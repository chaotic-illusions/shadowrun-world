import json
import os
from contextlib import asynccontextmanager
from pathlib import Path

from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
from fastapi import FastAPI, Depends, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from sqlalchemy import inspect, select, func, update as sql_update
from sqlalchemy.orm.exc import StaleDataError
from app.db.base import Base
from app.db.session import engine, async_session
from app.auth.core import hash_token
from app.data.catalog import OFFICIAL_BOOKS
from app.data.news_outlets import DEFAULT_NEWS_OUTLETS
from app.models.character import Character
from app.models.organization import Organization
from app.models.news import NewsItem, NewsOutlet
import app.models  # noqa: F401 -- registers all ORM models with Base.metadata

from app.routers import (
    characters, contacts, locations, organizations,
    reputation, adventure_logs, consequences, rtgs,
    matrix_hosts, matrix_runs, campaign, catalog, news,
)
from app.routers import auth as auth_router
from app.auth.dependencies import get_any_token
from app.services.campaign import get_campaign_state


async def _migrate_plaintext_owner_tokens():
    """One-time migration: hash any pre-existing plaintext owner_token values.

    SHA-256 hex digests are exactly 64 chars. Anything shorter is plaintext
    left over from before the token-hashing change and needs to be hashed.
    """
    async with async_session() as db:
        result = await db.execute(
            select(Character).where(
                Character.owner_token.isnot(None),
                func.length(Character.owner_token) != 64,
            )
        )
        rows = result.scalars().all()
        if not rows:
            return
        for char in rows:
            char.owner_token = hash_token(char.owner_token)
        await db.commit()
        print(f"[startup] Hashed {len(rows)} plaintext owner_token(s)")


async def _ensure_sqlite_column(table: str, column: str, definition: str) -> bool:
    """Ensure a legacy SQLite column exists and verify the postcondition.

    Two app processes may observe the missing column concurrently. The loser may
    receive a duplicate-column error; re-reading the schema distinguishes that
    harmless race from a migration failure.
    """
    async with engine.begin() as conn:
        rows = await conn.exec_driver_sql(f"PRAGMA table_info({table})")
        if column in {row[1] for row in rows.fetchall()}:
            return False
        try:
            await conn.exec_driver_sql(
                f"ALTER TABLE {table} ADD COLUMN {column} {definition}"
            )
        except Exception:
            rows = await conn.exec_driver_sql(f"PRAGMA table_info({table})")
            if column not in {row[1] for row in rows.fetchall()}:
                raise

        rows = await conn.exec_driver_sql(f"PRAGMA table_info({table})")
        if column not in {row[1] for row in rows.fetchall()}:
            raise RuntimeError(f"startup schema guard did not create {table}.{column}")
    return True


async def _ensure_character_deck_builder_state_column():
    """Startup safety migration for deck_builder_state on SQLite deployments.

    Some local/container setups may run newer app code against older DB files
    before Alembic is applied. Add the JSON column in place when missing.
    """
    if await _ensure_sqlite_column(
        "characters", "deck_builder_state", "JSON NOT NULL DEFAULT '{}'"
    ):
        print("[startup] Added characters.deck_builder_state column")


async def _ensure_character_chargen_state_column():
    """Startup safety migration for characters.chargen_state on SQLite deployments. create_all won't
    add columns to an existing characters table; add it in place when an older DB predates it.
    Idempotent.
    """
    if await _ensure_sqlite_column("characters", "chargen_state", "JSON NOT NULL DEFAULT '{}'"):
        print("[startup] Added characters.chargen_state column")


async def _ensure_character_condition_monitor_columns():
    """Startup safety migration for the condition-monitor columns on SQLite deployments.

    create_all only creates missing tables; it won't add columns to an existing characters
    table. Add them in place when an older DB file predates them. Idempotent.
    """
    added = []
    for column in ("physical_damage", "stun_damage", "physical_overflow"):
        if await _ensure_sqlite_column("characters", column, "INTEGER NOT NULL DEFAULT 0"):
            added.append(column)
    if added:
        print(f"[startup] Added characters columns: {', '.join(added)}")


async def _ensure_character_portrait_column():
    """Startup safety migration for characters.portrait_url on SQLite deployments. create_all won't
    add columns to an existing characters table; add it in place when an older DB predates it.
    Idempotent.
    """
    if await _ensure_sqlite_column("characters", "portrait_url", "VARCHAR(500)"):
        print("[startup] Added characters.portrait_url column")


async def _ensure_character_version_column():
    """Startup safety migration for the characters optimistic-lock column.

    create_all only creates missing tables; it won't add a column to an existing
    characters table. Add it in place when an older DB file predates the column.
    """
    if await _ensure_sqlite_column(
        "characters", "version", "INTEGER NOT NULL DEFAULT 0"
    ):
        print("[startup] Added characters.version column")


async def _ensure_character_origin_pc_id_column():
    """Startup safety migration for characters.origin_pc_id (the runner whose chargen made a contact
    NPC) on SQLite deployments. create_all won't add columns to an existing characters table; add
    it in place when an older DB predates it. Idempotent. The backfill of existing contacts is
    alembic a7d2e5c9b130's job, not this guard's.
    """
    if await _ensure_sqlite_column("characters", "origin_pc_id", "INTEGER"):
        print("[startup] Added characters.origin_pc_id column")


async def _ensure_character_real_name_columns():
    """Startup safety migration for the real-name columns (characters.first_name/last_name/
    real_name_known). Alembic c4d8e2f6a913 adds them too, and splits existing names into them."""
    specs = (
        ("first_name", "VARCHAR(100)"),
        ("last_name", "VARCHAR(100)"),
        ("real_name_known", "BOOLEAN NOT NULL DEFAULT 0"),
    )
    added = [column for column, definition in specs
             if await _ensure_sqlite_column("characters", column, definition)]
    if added:
        print(f"[startup] Added characters columns: {', '.join(added)}")


async def _ensure_character_attribute_losses_column():
    """Startup safety migration for characters.attribute_losses (alembic b7e4c9a2d518 adds it too).
    Must exist before any select(Character) emits every mapped column. Idempotent."""
    if await _ensure_sqlite_column("characters", "attribute_losses", "JSON NOT NULL DEFAULT '[]'"):
        print("[startup] Added characters.attribute_losses column")


async def _ensure_contact_type_column():
    """Startup safety migration for contacts.contact_type on SQLite deployments. create_all won't
    add columns to an existing contacts table; add it in place when an older DB predates it.
    Idempotent.
    """
    if await _ensure_sqlite_column("contacts", "contact_type", "VARCHAR(20)"):
        print("[startup] Added contacts.contact_type column")


async def _ensure_character_is_independent_column():
    """Startup safety migration for characters.is_independent on SQLite deployments. create_all won't
    add columns to an existing characters table; add it in place when an older DB predates it.
    Idempotent. Defaults 0 so existing NPCs read as "Unknown" (unchanged from prior behavior).
    """
    if await _ensure_sqlite_column("characters", "is_independent", "BOOLEAN NOT NULL DEFAULT 0"):
        print("[startup] Added characters.is_independent column")


async def _ensure_org_affiliation_contact_type_column():
    """Startup safety migration for organizations.affiliation_contact_type on SQLite deployments.
    create_all won't add columns to an existing organizations table; add it in place when an older DB
    predates it. Idempotent. Defaults NULL so existing orgs are non-linkable until designated.
    """
    if await _ensure_sqlite_column("organizations", "affiliation_contact_type", "VARCHAR(20)"):
        print("[startup] Added organizations.affiliation_contact_type column")


async def _ensure_org_standing_known_column():
    """Startup safety migration for org_standings.known (alembic a6c3e9f2d817 adds it too).
    Existing standings start known. Idempotent."""
    if await _ensure_sqlite_column("org_standings", "known", "BOOLEAN NOT NULL DEFAULT 1"):
        print("[startup] Added org_standings.known column")


async def _ensure_org_divisions_column():
    """Add the embedded division registry to legacy SQLite organization tables."""
    if await _ensure_sqlite_column("organizations", "divisions", "JSON NOT NULL DEFAULT '[]'"):
        print("[startup] Added organizations.divisions column")


async def _ensure_location_is_active_column():
    """Startup safety migration for locations.is_active on SQLite deployments. create_all won't
    add columns to an existing locations table; add it in place when an older DB predates it.
    Idempotent. Defaults 1 (active) so existing locations stay visible to players -- unchanged
    from prior behavior, which had no concept of hiding a location at all.
    """
    if await _ensure_sqlite_column("locations", "is_active", "BOOLEAN NOT NULL DEFAULT 1"):
        print("[startup] Added locations.is_active column")


async def _ensure_source_adventure_columns():
    """Startup safety migration for the published-adventure provenance column on the three
    world-entity tables. create_all won't add columns to existing tables. Idempotent.
    """
    for table in ("characters", "locations", "organizations"):
        if await _ensure_sqlite_column(table, "source_adventure", "VARCHAR(100)"):
            print(f"[startup] Added {table}.source_adventure column")


async def _ensure_catalog_scope_columns():
    """Add backward-safe world catalog scopes before full ORM reads."""
    for table in ("characters", "locations", "organizations"):
        if await _ensure_sqlite_column(
            table, "catalog_scope", "VARCHAR(20) NOT NULL DEFAULT 'reference'"
        ):
            print(f"[startup] Added {table}.catalog_scope column")


async def _ensure_character_math_spu_columns():
    """Startup safety migration for the Math SPU cyberware columns on SQLite deployments.

    create_all only creates missing tables; it won't add columns to an existing characters
    table. Add them in place when an older DB file predates them. Idempotent.
    """
    if await _ensure_sqlite_column(
        "characters", "math_spu_enabled", "BOOLEAN NOT NULL DEFAULT 0"
    ):
        print("[startup] Added characters.math_spu_enabled column")
    if await _ensure_sqlite_column(
        "characters", "math_spu_rating", "INTEGER NOT NULL DEFAULT 0"
    ):
        print("[startup] Added characters.math_spu_rating column")


async def _ensure_character_grade_approval_columns():
    """Startup safety migration for the Beta/Delta cyber grade GM-approval columns on SQLite
    deployments. create_all won't add columns to an existing characters table. Idempotent.
    """
    if await _ensure_sqlite_column(
        "characters", "beta_grade_approved", "BOOLEAN NOT NULL DEFAULT 0"
    ):
        print("[startup] Added characters.beta_grade_approved column")
    if await _ensure_sqlite_column(
        "characters", "delta_grade_approved", "BOOLEAN NOT NULL DEFAULT 0"
    ):
        print("[startup] Added characters.delta_grade_approved column")


async def _ensure_character_sheet_columns():
    """Startup safety migration for the promoted SR2 character-sheet columns.

    create_all only creates missing tables; it won't add columns to an existing
    characters table. Add each in place when an older DB file predates it. A
    select(Character) emits every mapped column, so these must exist before any
    full-ORM query runs. Idempotent.
    """
    specs = (
        ("strength", "INTEGER NOT NULL DEFAULT 0"),
        ("charisma", "INTEGER NOT NULL DEFAULT 0"),
        ("essence", "FLOAT NOT NULL DEFAULT 6.0"),
        ("body_index", "FLOAT NOT NULL DEFAULT 0.0"),
        ("magic_rating", "INTEGER NOT NULL DEFAULT 0"),
        ("magic_type", "VARCHAR(50)"),
        ("tradition", "VARCHAR(50)"),
        ("totem", "VARCHAR(50)"),
        ("nuyen", "INTEGER NOT NULL DEFAULT 0"),
        ("karma_pool", "INTEGER NOT NULL DEFAULT 1"),
        ("good_karma", "INTEGER NOT NULL DEFAULT 0"),
        ("karma_earned", "INTEGER NOT NULL DEFAULT 0"),
        ("lifestyle_level", "INTEGER"),
        ("lifestyle_permanent", "BOOLEAN NOT NULL DEFAULT 0"),
        ("is_draft", "BOOLEAN NOT NULL DEFAULT 0"),
        ("priorities", "JSON NOT NULL DEFAULT '{}'"),
        ("skills", "JSON NOT NULL DEFAULT '[]'"),
        ("spells", "JSON NOT NULL DEFAULT '[]'"),
        ("adept_powers", "JSON NOT NULL DEFAULT '[]'"),
        ("gear", "JSON NOT NULL DEFAULT '{}'"),
    )
    added = []
    for column, definition in specs:
        if await _ensure_sqlite_column("characters", column, definition):
            added.append(column)
    if added:
        print(f"[startup] Added characters columns: {', '.join(added)}")


async def _ensure_matrix_run_version_column():
    """Startup safety migration for the matrix_runs optimistic-lock column.

    create_all only creates missing tables; it won't add a column to an existing
    matrix_runs table. Add it in place when an older DB file predates the column.
    """
    if await _ensure_sqlite_column(
        "matrix_runs", "version", "INTEGER NOT NULL DEFAULT 0"
    ):
        print("[startup] Added matrix_runs.version column")


async def _ensure_matrix_run_owner_token_hash_column():
    """Startup safety migration for the matrix_runs owner_token_hash column.

    create_all only creates missing tables; it won't add a column to an existing
    matrix_runs table. A DB created before owner-scoping was added lacks this column,
    and since the model selects it on every query, EVERY matrix-run request 500s until
    it exists. Add the column (and its declared index) in place, idempotently.
    """
    added = await _ensure_sqlite_column(
        "matrix_runs", "owner_token_hash", "VARCHAR(64)"
    )
    async with engine.begin() as conn:
        # The model declares this column indexed; mirror that so reflection/create_all and
        # owner lookups match the ORM intent (idempotent via IF NOT EXISTS).
        await conn.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_matrix_runs_owner_token_hash "
            "ON matrix_runs (owner_token_hash)"
        )
        rows = await conn.exec_driver_sql("PRAGMA index_list(matrix_runs)")
        if "ix_matrix_runs_owner_token_hash" not in {row[1] for row in rows.fetchall()}:
            raise RuntimeError("startup schema guard did not create matrix owner index")
    if added:
        print("[startup] Added matrix_runs.owner_token_hash column")


async def _ensure_matrix_run_aar_acknowledged_column():
    """Startup safety migration for the matrix_runs after-action-report gate column.

    create_all only creates missing tables; it won't add a column to an existing matrix_runs table.
    The run-start gate and the GM AAR review view both read this column, so an older DB file that
    predates it would 500 on those paths until it exists. Add it in place, idempotently.
    """
    if await _ensure_sqlite_column(
        "matrix_runs", "aar_acknowledged", "BOOLEAN NOT NULL DEFAULT 0"
    ):
        print("[startup] Added matrix_runs.aar_acknowledged column")


async def _ensure_matrix_host_id_code_column():
    """Startup safety migration for matrix_hosts.id_code on SQLite deployments.

    create_all only creates missing tables; it won't add a column to an existing
    matrix_hosts table. Add it in place when an older DB file predates the column.
    """
    if await _ensure_sqlite_column("matrix_hosts", "id_code", "VARCHAR(20)"):
        print("[startup] Added matrix_hosts.id_code column")


async def _ensure_matrix_host_trap_doors_json_column():
    """Startup safety migration for matrix_hosts.trap_doors_json on SQLite deployments.

    create_all only creates missing tables; it won't add a column to an existing
    matrix_hosts table. The reconciliation query in _ensure_matrix_host_trap_dest_column
    reads this column, so it must exist before that guard runs.
    """
    if await _ensure_sqlite_column("matrix_hosts", "trap_doors_json", "JSON"):
        print("[startup] Added matrix_hosts.trap_doors_json column")


async def _ensure_matrix_host_trap_dest_column():
    """Startup safety migration for matrix_hosts.is_trap_door_dest on SQLite deployments.

    create_all only creates missing tables; it won't add a column to an existing
    matrix_hosts table. Add it in place when an older DB file predates the column.
    """
    added = await _ensure_sqlite_column(
        "matrix_hosts", "is_trap_door_dest", "BOOLEAN NOT NULL DEFAULT 0"
    )
    if added:
        print("[startup] Added matrix_hosts.is_trap_door_dest column")
    async with engine.begin() as conn:
        # Reconcile is_trap_door_dest to the canonical truth: a host is a trap-door destination IFF
        # some host's trap_doors_json names it. The flag is fully derived now (the manual toggles
        # were removed), so flip BOTH directions -- set it on referenced hosts and clear it on
        # hosts no longer referenced (e.g. stale legacy/manual flags). The WHERE guard keeps it
        # idempotent: only rows whose flag disagrees with the derived truth are touched.
        ref_subquery = """
                SELECT DISTINCT json_extract(td.value, '$.destination_host_id')
                FROM matrix_hosts mh,
                     json_each(CASE WHEN json_valid(mh.trap_doors_json)
                                    THEN mh.trap_doors_json ELSE '[]' END) td
                WHERE json_extract(td.value, '$.destination_host_id') IS NOT NULL
        """
        result = await conn.exec_driver_sql(
            f"""
            UPDATE matrix_hosts
               SET is_trap_door_dest = CASE WHEN id IN ({ref_subquery}) THEN 1 ELSE 0 END
             WHERE is_trap_door_dest <> CASE WHEN id IN ({ref_subquery}) THEN 1 ELSE 0 END
            """
        )
        if result.rowcount and result.rowcount > 0:
            print(f"[startup] Reconciled {result.rowcount} trap-door destination flag(s)")


async def _ensure_adventure_run_number_schema():
    """Establish atomic run allocation invariants on legacy SQLite databases."""
    async with engine.begin() as conn:
        await conn.exec_driver_sql(
            """
            WITH duplicate_rows AS (
                SELECT id,
                       ROW_NUMBER() OVER (ORDER BY run_number, id) AS offset
                  FROM adventure_logs
                 WHERE id NOT IN (
                           SELECT MIN(id)
                             FROM adventure_logs
                            WHERE run_number IS NOT NULL
                            GROUP BY run_number
                       )
                   AND run_number IS NOT NULL
            ), maximum AS (
                SELECT COALESCE(MAX(run_number), 0) AS value FROM adventure_logs
            )
            UPDATE adventure_logs
               SET run_number = (SELECT value FROM maximum)
                                + (SELECT offset FROM duplicate_rows WHERE duplicate_rows.id = adventure_logs.id)
             WHERE id IN (SELECT id FROM duplicate_rows)
            """
        )
        await conn.exec_driver_sql(
            "CREATE UNIQUE INDEX IF NOT EXISTS ux_adventure_logs_run_number "
            "ON adventure_logs (run_number)"
        )
        rows = await conn.exec_driver_sql("PRAGMA index_list(adventure_logs)")
        indexes = {row[1]: bool(row[2]) for row in rows.fetchall()}
        if not indexes.get("ux_adventure_logs_run_number"):
            raise RuntimeError("startup schema guard did not create unique adventure run index")
        await conn.exec_driver_sql(
            "INSERT INTO adventure_run_counter (id, last_run_number) VALUES "
            "(1, (SELECT COALESCE(MAX(run_number), 0) FROM adventure_logs)) "
            "ON CONFLICT(id) DO UPDATE SET last_run_number = "
            "MAX(adventure_run_counter.last_run_number, excluded.last_run_number)"
        )
        row = await conn.exec_driver_sql(
            "SELECT last_run_number FROM adventure_run_counter WHERE id = 1"
        )
        if row.scalar_one_or_none() is None:
            raise RuntimeError("startup schema guard did not seed adventure run counter")


async def _ensure_campaign_state_enabled_books_column():
    """Startup safety migration for campaign_state.enabled_books on SQLite.

    create_all only creates missing tables; it won't add a column to an existing
    campaign_state table. get_campaign_state() emits every mapped column, so this
    must exist before the row is seeded below. Idempotent.

    Default matches app.models.campaign's default: every official book on -- so a
    campaign_state row from before this column existed gets backfilled the same way
    a brand-new campaign would.
    """
    default_books = json.dumps(list(OFFICIAL_BOOKS))
    if await _ensure_sqlite_column(
        "campaign_state", "enabled_books", f"JSON NOT NULL DEFAULT '{default_books}'"
    ):
        print("[startup] Added campaign_state.enabled_books column")


async def _ensure_campaign_state():
    """Seed the single CampaignState row at startup for timeline continuity.

    create_all builds the table on fresh DBs; this seeds its one row from the
    legacy per-log tick total so decay stamps stay continuous on existing DBs.
    """
    async with async_session() as db:
        await get_campaign_state(db)


async def _ensure_campaign_pc_affiliation_backfilled_column():
    """Startup safety migration for campaign_state.pc_affiliation_backfilled on SQLite. Must exist
    before get_campaign_state() emits every mapped column. Idempotent.
    """
    if await _ensure_sqlite_column(
        "campaign_state", "pc_affiliation_backfilled", "BOOLEAN NOT NULL DEFAULT 0"
    ):
        print("[startup] Added campaign_state.pc_affiliation_backfilled column")


async def _ensure_campaign_adept_attrs_backfilled_column():
    """Startup safety migration for campaign_state.adept_attrs_backfilled on SQLite. Must exist
    before get_campaign_state() emits every mapped column. Idempotent.
    """
    if await _ensure_sqlite_column(
        "campaign_state", "adept_attrs_backfilled", "BOOLEAN NOT NULL DEFAULT 0"
    ):
        print("[startup] Added campaign_state.adept_attrs_backfilled column")


async def _ensure_adventure_log_karma_awards_column():
    """Startup safety migration for adventure_logs.karma_awards on SQLite. Must exist before any
    select(AdventureLog) emits every mapped column. Idempotent.
    """
    if await _ensure_sqlite_column("adventure_logs", "karma_awards", "JSON NOT NULL DEFAULT '{}'"):
        print("[startup] Added adventure_logs.karma_awards column")


async def _ensure_campaign_team_karma_column():
    """Startup safety migration for campaign_state.team_karma on SQLite. Must exist before
    get_campaign_state() emits every mapped column. Idempotent.
    """
    if await _ensure_sqlite_column("campaign_state", "team_karma", "INTEGER NOT NULL DEFAULT 2"):
        print("[startup] Added campaign_state.team_karma column")


async def _backfill_pc_affiliation_once():
    """One-time: set is_independent=True for every existing PC (runners default to "Independent"),
    guarded by campaign_state.pc_affiliation_backfilled so a deliberate later "Unknown" is never
    re-flipped on restart. NPCs (default Unknown) are untouched. is_independent only matters when a
    character has no org, so setting it on org-affiliated PCs is harmless.
    """
    async with async_session() as db:
        state = await get_campaign_state(db)
        if state.pc_affiliation_backfilled:
            return
        result = await db.execute(
            sql_update(Character).where(Character.is_pc == True).values(is_independent=True)  # noqa: E712
        )
        state.pc_affiliation_backfilled = True
        await db.commit()
        if result.rowcount:
            print(f"[startup] Backfilled {result.rowcount} PC(s) to Independent affiliation")

def _adept_attr_bonus(adept_powers) -> dict[str, int]:
    """Improved Physical Attributes levels per attribute on an adept's power lines: a catalog
    ``modsAttr`` power adds level x modsAttr to the line's ``attr`` (Body when unset, as the
    builder reads it). Mirrors shared.js adeptPowerMod."""
    from app.data import catalog as cat
    mods = {p["n"]: p["modsAttr"] for p in cat.get_catalog("adept_powers") if p.get("modsAttr")}
    out: dict[str, int] = {}
    for line in adept_powers or []:
        if not isinstance(line, dict) or line.get("name") not in mods:
            continue
        # Power lines are player-written JSON: a level that isn't a sane whole number is skipped
        # rather than allowed to stop the server from starting.
        try:
            lvl = int(line.get("lvl") or 1)
        except (TypeError, ValueError):
            continue
        if not 1 <= lvl <= 20:
            continue
        attr = line.get("attr") or "body"
        out[attr] = out.get(attr, 0) + int(mods[line["name"]]) * lvl
    return out


async def _backfill_adept_attrs_once():
    """One-time: the stored attribute columns now include Improved Physical Attributes (the
    builder's finalAttr adds it, the play sheet writes it back), but adepts committed before that
    were stored without it. Add each one's levels to its column, guarded by
    campaign_state.adept_attrs_backfilled so a restart never adds them twice. Goes through the ORM
    so the optimistic-lock version bumps.
    """
    async with async_session() as db:
        state = await get_campaign_state(db)
        if state.adept_attrs_backfilled:
            return
        fixed = 0
        for char in (await db.execute(select(Character))).scalars():
            bonus = _adept_attr_bonus(char.adept_powers)
            for attr, levels in bonus.items():
                if levels and attr in ("body", "strength", "quickness"):
                    setattr(char, attr, (getattr(char, attr) or 0) + levels)
            if any(bonus.values()):
                fixed += 1
        state.adept_attrs_backfilled = True
        await db.commit()
        if fixed:
            print(f"[startup] Added Improved Physical Attributes to the stored attributes of {fixed} adept(s)")


async def _strip_division_headquarters():
    """Divisions no longer have a ``headquarters`` field, and the division schema forbids unknown
    keys -- a stored division still carrying it would fail every organization read. Remove it in
    place (rebuild + reassign the JSON). Idempotent.
    """
    async with async_session() as db:
        rows = (await db.execute(select(Organization.id, Organization.divisions))).all()
        fixed = 0
        for org_id, divisions in rows:
            if not any(isinstance(d, dict) and "headquarters" in d for d in (divisions or [])):
                continue
            cleaned = [
                {k: v for k, v in d.items() if k != "headquarters"} if isinstance(d, dict) else d
                for d in divisions
            ]
            await db.execute(sql_update(Organization).where(Organization.id == org_id).values(divisions=cleaned))
            fixed += 1
        if fixed:
            await db.commit()
            print(f"[startup] Removed division headquarters from {fixed} organization(s)")


def _alembic_head() -> str:
    cfg = AlembicConfig()
    cfg.set_main_option("script_location", str(Path(__file__).resolve().parent.parent / "alembic"))
    return ScriptDirectory.from_config(cfg).get_current_head()


async def _seed_news_outlets():
    """Fill a news_outlets table that startup has just created: the starter outlets, plus any
    outlet a headline already credits (headlines may predate the outlet list).

    Runs only on the boot that creates the table, so outlets the GM deletes stay deleted.
    """
    async with async_session() as db:
        if await db.scalar(select(func.count()).select_from(NewsOutlet)):
            return
        in_use = [o for o in (await db.execute(select(NewsItem.outlet).distinct())).scalars() if o]
        names: dict[str, str] = {}  # casefold -> first spelling seen; names are unique ignoring case
        for name in [*DEFAULT_NEWS_OUTLETS, *in_use]:
            names.setdefault(name.casefold(), name)
        db.add_all([NewsOutlet(name=name) for name in names.values()])
        # Credit each headline with the exact listed spelling, so renames and in-use checks match it.
        for name in in_use:
            if names[name.casefold()] != name:
                await db.execute(
                    sql_update(NewsItem).where(NewsItem.outlet == name).values(outlet=names[name.casefold()])
                )
        await db.commit()
    print(f"[startup] Added {len(names)} news outlets")


async def _stamp_unversioned_db():
    """A DB built by create_all + the guards above has no alembic_version row, so a later
    ``alembic upgrade head`` would replay the baseline and fail on "table already exists". Record
    it at the current head (the guards have just brought it there). A DB that already carries a
    revision is left alone.
    """
    async with engine.begin() as conn:
        rows = await conn.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='alembic_version'"
        )
        if rows.fetchall():
            return
        head = _alembic_head()
        await conn.exec_driver_sql(
            "CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL, "
            "CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num))"
        )
        await conn.exec_driver_sql("INSERT INTO alembic_version (version_num) VALUES (?)", (head,))
    print(f"[startup] Stamped database at alembic revision {head}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        os.makedirs("data", exist_ok=True)
        async with engine.begin() as conn:
            had_news_outlets = await conn.run_sync(lambda c: inspect(c).has_table("news_outlets"))
            await conn.run_sync(Base.metadata.create_all)
        # Column guards MUST run before any full-ORM query below: a select(Character) emits every
        # mapped column, so a new column that a guard adds would otherwise raise "no such column"
        # on an existing DB before the guard has a chance to add it.
        await _ensure_character_deck_builder_state_column()
        await _ensure_character_math_spu_columns()
        await _ensure_character_grade_approval_columns()
        await _ensure_character_sheet_columns()
        await _ensure_character_chargen_state_column()
        await _ensure_character_condition_monitor_columns()
        await _ensure_character_portrait_column()
        await _ensure_character_version_column()
        await _ensure_character_origin_pc_id_column()
        await _ensure_character_real_name_columns()
        await _ensure_character_attribute_losses_column()
        await _ensure_contact_type_column()
        await _ensure_character_is_independent_column()
        await _ensure_org_affiliation_contact_type_column()
        await _ensure_org_divisions_column()
        await _ensure_org_standing_known_column()
        await _ensure_location_is_active_column()
        await _ensure_source_adventure_columns()
        await _ensure_catalog_scope_columns()
        await _ensure_matrix_run_version_column()
        await _ensure_matrix_run_owner_token_hash_column()
        await _ensure_matrix_run_aar_acknowledged_column()
        await _ensure_matrix_host_id_code_column()
        await _ensure_matrix_host_trap_doors_json_column()
        await _ensure_matrix_host_trap_dest_column()
        await _migrate_plaintext_owner_tokens()
        await _ensure_adventure_log_karma_awards_column()
        await _ensure_adventure_run_number_schema()
        await _ensure_campaign_state_enabled_books_column()
        await _ensure_campaign_pc_affiliation_backfilled_column()
        await _ensure_campaign_adept_attrs_backfilled_column()
        await _ensure_campaign_team_karma_column()
        await _ensure_campaign_state()
        await _backfill_pc_affiliation_once()
        await _backfill_adept_attrs_once()
        await _strip_division_headquarters()
        if not had_news_outlets:
            await _seed_news_outlets()
        await _stamp_unversioned_db()
        yield
    finally:
        await engine.dispose()


app = FastAPI(
    title="Shadowrun World Engine",
    description=(
        "GM toolkit for Shadowrun 2nd Edition. "
        "Track characters, contacts, locations, organizations, reputation, "
        "adventure logs, and consequence suggestions."
    ),
    version="0.1.0",
    lifespan=lifespan,
)

# CORS -- configurable via CORS_ORIGINS env var (comma-separated).
# Local dev default: * (open). Production: set to your server's URL, e.g.
#   CORS_ORIGINS=https://yourserver.example.com
# Since the frontend is served from the same FastAPI origin, CORS mainly
# protects against cross-site requests from other domains.
_cors_raw = os.environ.get("CORS_ORIGINS", "*")
_cors_origins = [o.strip() for o in _cors_raw.split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-Admin-Token", "X-User-Token", "X-Runner-View"],
)


@app.exception_handler(StaleDataError)
async def _stale_data_handler(request: Request, exc: StaleDataError):
    """A concurrent writer bumped the optimistic-lock version mid-request.

    Surfaces as 409 so the client can reload current state and retry rather than
    silently clobbering the other writer's update.
    """
    return JSONResponse(
        status_code=409,
        content={"detail": "This record was modified by another request. Reload and retry."},
    )


# Auth routes are unprotected (verify, set-password handle their own validation)
app.include_router(auth_router.router, prefix="/auth", tags=["Auth"])

# All world-data routes require a valid token (admin or user)
_auth = [Depends(get_any_token)]
app.include_router(characters.router,     prefix="/characters",    tags=["Characters"],        dependencies=_auth)
app.include_router(contacts.router,       prefix="/contacts",      tags=["Contacts"],           dependencies=_auth)
app.include_router(locations.router,      prefix="/locations",     tags=["Locations"],          dependencies=_auth)
app.include_router(organizations.router,  prefix="/organizations", tags=["Organizations"],      dependencies=_auth)
app.include_router(reputation.router,     prefix="/reputation",    tags=["Reputation"],         dependencies=_auth)
app.include_router(adventure_logs.router, prefix="/runs",          tags=["Adventure Logs"],     dependencies=_auth)
app.include_router(consequences.router,   prefix="/consequences",  tags=["Consequence Engine"], dependencies=_auth)
app.include_router(rtgs.router,           prefix="/rtgs",          tags=["RTGs"],               dependencies=_auth)
app.include_router(matrix_hosts.router,   prefix="/matrix-hosts",  tags=["Matrix Hosts"],       dependencies=_auth)
app.include_router(matrix_runs.router,    prefix="/matrix-runs2",  tags=["Matrix Runs SR2"],    dependencies=_auth)
app.include_router(campaign.router,       prefix="/campaign",      tags=["Campaign Clock"],     dependencies=_auth)
app.include_router(catalog.router,        prefix="/catalog",       tags=["Catalog"],            dependencies=_auth)
app.include_router(news.router,           prefix="/news",          tags=["News Ticker"],        dependencies=_auth)

app.mount("/ui", StaticFiles(directory="frontend", html=True), name="frontend")
# StaticFiles checks the directory exists at construction time (module import, before the lifespan
# startup hook runs), so create it here rather than in lifespan().
os.makedirs("data/uploads/portraits", exist_ok=True)
app.mount("/uploads", StaticFiles(directory="data/uploads"), name="uploads")


@app.get("/", tags=["Info"], include_in_schema=False)
async def root():
    return RedirectResponse(url="/ui/")
