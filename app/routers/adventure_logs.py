import re
from datetime import date
from typing import Literal, Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.dependencies import get_db
from app.models.adventure_log import AdventureLog, AdventureRunCounter
from app.models.character import Character
from app.models.contact import Contact
from app.models.location import Location
from app.models.organization import Organization
from app.models.reputation import Reputation, OrgStanding
from app.schemas.adventure_log import (
    AdventureLogCreate, AdventureLogUpdate, AdventureLogRead, AdventureLogSummary, RunKarmaAwards,
)
from app.services.campaign import current_tick
from app.services.consequence_engine import suggest
from app.services.heat_calculator import (
    compute_ripple, heat_label, standing_label,
    current_heat, current_pa, pa_label, street_cred_label, notoriety_label, team_street_cred_label,
    clamp_street_cred, clamp_notoriety,
)
from app.auth.dependencies import get_admin_token, get_any_token, require_admin_view
from app.services.karma import apply_karma_award


# -- Narrative parsing schemas ---------------------------------
class NarrativeParseRequest(BaseModel):
    narrative: str
    participant_ids: list[int] = []


class ChangeItem(BaseModel):
    type: Literal["street_cred", "notoriety", "public_awareness", "org_standing", "heat"]
    character_id: int
    character_name: Optional[str] = None
    delta: int
    org_id: Optional[int] = None
    org_name: Optional[str] = None
    reason: Optional[str] = None
    # org_standing only. True: the standing is hidden from the runner after this change; False:
    # revealed. None leaves an existing standing as it is (a new one starts known).
    hidden: Optional[bool] = None


class ApplyChangesRequest(BaseModel):
    changes: list[ChangeItem]
    tick_count: int = 0


router = APIRouter()

_LOAD_OPTS = [
    selectinload(AdventureLog.participants),
    selectinload(AdventureLog.locations_involved),
    selectinload(AdventureLog.orgs_involved),
]


async def _get_or_404(db: AsyncSession, log_id: int) -> AdventureLog:
    result = await db.execute(
        select(AdventureLog).options(*_LOAD_OPTS).where(AdventureLog.id == log_id)
    )
    log = result.scalars().first()
    if not log:
        raise HTTPException(status_code=404, detail="Adventure log not found")
    return log


async def _resolve_relations(
    db: AsyncSession, log: AdventureLog,
    participant_ids: list[int] | None,
    location_ids: list[int] | None,
    org_ids: list[int] | None,
):
    """Resolve M2M relation IDs to ORM objects, raising 422 for any missing IDs."""
    if participant_ids is not None:
        result = await db.execute(select(Character).where(Character.id.in_(participant_ids)))
        found = result.scalars().all()
        if len(found) != len(participant_ids):
            found_ids = {c.id for c in found}
            missing = sorted(set(participant_ids) - found_ids)
            raise HTTPException(status_code=422, detail=f"Unknown character IDs: {missing}")
        log.participants = found

    if location_ids is not None:
        result = await db.execute(select(Location).where(Location.id.in_(location_ids)))
        found = result.scalars().all()
        if len(found) != len(location_ids):
            found_ids = {loc.id for loc in found}
            missing = sorted(set(location_ids) - found_ids)
            raise HTTPException(status_code=422, detail=f"Unknown location IDs: {missing}")
        log.locations_involved = found

    if org_ids is not None:
        result = await db.execute(select(Organization).where(Organization.id.in_(org_ids)))
        found = result.scalars().all()
        if len(found) != len(org_ids):
            found_ids = {o.id for o in found}
            missing = sorted(set(org_ids) - found_ids)
            raise HTTPException(status_code=422, detail=f"Unknown organization IDs: {missing}")
        log.orgs_involved = found


async def _allocate_run_number(db: AsyncSession) -> int:
    next_existing = (
        select(func.coalesce(func.max(AdventureLog.run_number), 0) + 1)
        .scalar_subquery()
    )
    result = await db.execute(
        sqlite_insert(AdventureRunCounter)
        .values(id=1, last_run_number=next_existing)
        .on_conflict_do_update(
            index_elements=[AdventureRunCounter.id],
            set_={
                "last_run_number": func.max(
                    AdventureRunCounter.last_run_number + 1,
                    next_existing,
                )
            },
        )
        .returning(AdventureRunCounter.last_run_number)
    )
    return result.scalar_one()


@router.get("/party-stats")
async def party_stats(
    auth: dict = Depends(get_any_token),
    db: AsyncSession = Depends(get_db),
):
    """Return party-wide heat and team reputation (active PCs only).

    Players don't get standings toward inactive (GM-concealed) orgs, or hidden standings.
    """
    privileged = bool(auth.get("is_admin")) and not auth.get("view_as_player")
    tick = await current_tick(db)

    # Unfinished builder drafts aren't on the team yet; they'd drag the averages toward 0.
    all_pcs_result = await db.execute(
        select(Character).where(Character.is_pc == True, Character.is_draft == False)  # noqa: E712
    )
    all_pcs = all_pcs_result.scalars().all()
    pc_ids = [c.id for c in all_pcs]

    rep_scores = []
    notoriety_scores = []
    pa_scores = []
    heat_values = []
    char_rep_map: dict[int, dict] = {}

    if pc_ids:
        reps_result = await db.execute(
            select(Reputation).where(Reputation.character_id.in_(pc_ids))
        )
        rep_by_char = {r.character_id: r for r in reps_result.scalars().all()}

        for pc in all_pcs:
            r = rep_by_char.get(pc.id)
            sc = clamp_street_cred((r.street_cred if r else 0) or 0)
            not_ = clamp_notoriety((r.notoriety if r else 0) or 0)
            pa_eff = current_pa(r.public_awareness, r.pa_stamped_tick, tick, pc.is_active) if r else 0
            heat_eff = current_heat(r.heat, r.heat_stamped_tick, tick, pc.is_active) if r else 0

            if pc.is_active:
                rep_scores.append(sc)
                notoriety_scores.append(not_)
                pa_scores.append(pa_eff)
                heat_values.append(heat_eff)

            # Street cred (-20..+20, professional reputation) and notoriety (0..20, infamy) are
            # separate scales with their own labels.
            char_rep_map[pc.id] = {
                "street_cred": sc,
                "street_cred_tier": street_cred_label(sc),
                "notoriety": not_,
                "notoriety_tier": notoriety_label(not_),
                "pa": pa_eff,
                "pa_tier": pa_label(pa_eff),
                "heat": heat_eff,
                "heat_label": heat_label(heat_eff),
                "is_active": pc.is_active,
            }

    # Org standings for all PCs (standings don't decay)
    standings_result = await db.execute(
        select(OrgStanding).where(OrgStanding.character_id.in_(pc_ids))
    ) if pc_ids else None
    all_standings = standings_result.scalars().all() if standings_result else []
    if not privileged:
        all_standings = [s for s in all_standings if s.known]

    org_ids_needed = {s.organization_id for s in all_standings}
    org_name_map: dict[int, str] = {}
    if org_ids_needed:
        orgs_result = await db.execute(
            select(Organization).where(Organization.id.in_(org_ids_needed))
        )
        org_name_map = {o.id: o.name for o in orgs_result.scalars().all() if privileged or o.is_active}
        if not privileged:
            all_standings = [s for s in all_standings if s.organization_id in org_name_map]

    standings_by_char: dict[int, list] = {}
    for s in all_standings:
        eff = s.standing or 0
        standings_by_char.setdefault(s.character_id, []).append({
            "id": s.id,
            "org_id": s.organization_id,
            "org_name": org_name_map.get(s.organization_id, f"Org #{s.organization_id}"),
            "standing": eff,
            "label": standing_label(eff),
            "known": s.known,
        })

    for pc_id in char_rep_map:
        char_rep_map[pc_id]["standings"] = sorted(
            standings_by_char.get(pc_id, []),
            key=lambda x: x["org_name"].lower(),
        )

    party_heat = max(heat_values) if heat_values else 0
    team_score = round(sum(rep_scores) / len(rep_scores)) if rep_scores else 0  # average street cred
    team_notoriety = round(sum(notoriety_scores) / len(notoriety_scores)) if notoriety_scores else 0
    avg_pa = round(sum(pa_scores) / len(pa_scores)) if pa_scores else 0

    return {
        "heat": party_heat,
        "heat_label": heat_label(party_heat),
        "team_rep_score": team_score,
        "team_rep_tier": team_street_cred_label(team_score),
        "team_notoriety_score": team_notoriety,
        "team_notoriety_tier": notoriety_label(team_notoriety),
        "avg_pa": avg_pa,
        "pa_tier": pa_label(avg_pa),
        "char_rep": char_rep_map,
    }


@router.get("/", response_model=list[AdventureLogSummary])
async def list_logs(
    outcome: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
):
    q = select(AdventureLog)
    if outcome:
        q = q.where(AdventureLog.outcome == outcome)
    result = await db.execute(
        q.order_by(AdventureLog.session_date.desc(), AdventureLog.run_number.desc())
    )
    return result.scalars().all()


@router.post("/", response_model=AdventureLogRead, status_code=201)
async def create_log(
    body: AdventureLogCreate,
    db: AsyncSession = Depends(get_db),
    _: str = Depends(get_admin_token),
):
    data = body.model_dump(exclude={"participant_ids", "location_ids", "org_ids"})
    data["run_number"] = await _allocate_run_number(db)

    if data.get("outcome_tags"):
        data["consequences_suggested"] = suggest(data["outcome_tags"])

    participant_count = len(body.participant_ids)
    heat_deltas = [
        ch["delta"] for ch in (data.get("changes_applied") or [])
        if ch.get("type") == "heat" and isinstance(ch.get("delta"), (int, float))
    ]
    data["heat"] = round(sum(heat_deltas) / participant_count) if participant_count and heat_deltas else 0

    log = AdventureLog(**data)

    # Resolve M2M relations on the transient object BEFORE db.add().
    # Setting relationship attributes on a post-flush persistent object triggers
    # a sync lazy load, which is illegal in async SQLAlchemy (MissingGreenlet).
    await _resolve_relations(db, log, body.participant_ids, body.location_ids, body.org_ids)

    db.add(log)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Adventure run number already exists") from exc
    return await _get_or_404(db, log.id)


def _named_in(text: str, name: str | None) -> bool:
    """Whole-word, case-insensitive match of an entity name in the run summary."""
    if not name or len(name) < 4:
        return False
    return re.search(rf"(?<!\w){re.escape(name.casefold())}(?!\w)", text) is not None


def _real_name(c: Character) -> str:
    return " ".join(p for p in ((c.first_name or "").strip(), (c.last_name or "").strip()) if p)


def _person_named_in(text: str, c: Character) -> bool:
    """An NPC is named by their alias, their full real name or their real last name. This is the
    GM-only parser, so a real name still hidden from players counts too."""
    return any(_named_in(text, n) for n in (c.name, _real_name(c), c.last_name))


async def _parse_world_context(db: AsyncSession, narrative: str, participant_ids: list[int]) -> dict:
    """What the parser may see: the runners, plus the entities that are active or named.

    Only these IDs can come back in a proposal, so the model has nothing else to guess from.
    """
    if not participant_ids:
        raise HTTPException(status_code=422, detail="Select the runners on this run before parsing")
    runners = (await db.execute(
        select(Character).where(Character.id.in_(participant_ids), Character.is_pc == True)  # noqa: E712
    )).scalars().all()
    if len(runners) != len(set(participant_ids)):
        raise HTTPException(status_code=422, detail="Every selected participant must be a player character")
    runner_ids = [c.id for c in runners]
    text = narrative.casefold()

    reps = {r.character_id: r for r in (await db.execute(
        select(Reputation).where(Reputation.character_id.in_(runner_ids))
    )).scalars().all()}
    standings = (await db.execute(
        select(OrgStanding).where(OrgStanding.character_id.in_(runner_ids))
    )).scalars().all()
    contacts = (await db.execute(
        select(Contact).where(Contact.owner_id.in_(runner_ids))
    )).scalars().all()
    affiliations = [
        {"character_id": c.owner_id, "org_id": c.organization_id}
        for c in contacts if c.npc_id is None and c.organization_id
    ]

    all_orgs = (await db.execute(select(Organization))).scalars().all()
    wanted_orgs = {s.organization_id for s in standings} | {a["org_id"] for a in affiliations}
    orgs = [o for o in all_orgs if o.is_active or o.id in wanted_orgs or _named_in(text, o.name)]
    org_names = {o.id: o.name for o in all_orgs}

    locations = [
        loc for loc in (await db.execute(select(Location))).scalars().all()
        if loc.is_active or _named_in(text, loc.name)
    ]
    npcs = [
        c for c in (await db.execute(
            select(Character).where(Character.is_pc == False, Character.is_draft == False)  # noqa: E712
        )).scalars().all()
        if _person_named_in(text, c)
    ]

    tick = await current_tick(db)

    def rep_of(c: Character) -> dict:
        r = reps.get(c.id)
        return {
            "street_cred": r.street_cred if r else 0, "notoriety": r.notoriety if r else 0,
            "public_awareness": current_pa(r.public_awareness, r.pa_stamped_tick, tick, c.is_active) if r else 0,
            "heat": current_heat(r.heat, r.heat_stamped_tick, tick, c.is_active) if r else 0,
        }

    return {
        "campaign": {"current_tick": tick},
        "participants": [
            {
                "id": c.id, "name": c.name, **rep_of(c),
                "standings": [
                    {"org_id": s.organization_id, "org_name": org_names.get(s.organization_id),
                     "standing": s.standing}
                    for s in standings if s.character_id == c.id
                ],
            }
            for c in runners
        ],
        "affiliations": affiliations,
        "organizations": [
            {"id": o.id, "name": o.name, "org_type": o.org_type, "tier": o.tier,
             "ally_ids": o.ally_ids or [], "enemy_ids": o.enemy_ids or []}
            for o in orgs
        ],
        "locations": [
            {"id": loc.id, "name": loc.name, "location_type": loc.location_type,
             "city": loc.city, "district": loc.district}
            for loc in locations
        ],
        "people": (
            [{"name": c.name, "title": c.title, "organization_id": c.organization_id,
              **({"real_name": _real_name(c)} if _real_name(c) else {})} for c in npcs]
            + [{"name": c.name, "contact_of": c.owner_id, "profession": c.profession,
                "organization_id": c.organization_id} for c in contacts if c.npc_id is not None]
        ),
    }


@router.post("/parse-narrative")
async def parse_run_narrative(
    body: NarrativeParseRequest,
    db: AsyncSession = Depends(get_db),
    _: str = Depends(get_admin_token),
):
    """Use Claude to parse a GM narrative into structured run data + proposed world changes."""
    from app.services.secrets import get_api_key
    if not get_api_key():
        raise HTTPException(status_code=503, detail="Anthropic API key is not configured")
    if not body.narrative.strip():
        raise HTTPException(status_code=422, detail="Run summary is empty")

    from app.services.narrative_parser import parse_narrative

    world_context = await _parse_world_context(db, body.narrative, body.participant_ids)

    try:
        result = await parse_narrative(body.narrative, world_context)
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Narrative parsing failed: {e}")

    # Faction ripple reaches allies and enemies even when they were not in the parse context.
    orgs = (await db.execute(select(Organization))).scalars().all()
    org_map = {
        o.id: {"name": o.name, "ally_ids": o.ally_ids or [], "enemy_ids": o.enemy_ids or []}
        for o in orgs
    }
    ripple_index: dict[tuple, dict] = {}
    for ch in result.get("proposed_changes", []):
        if ch.get("type") == "org_standing" and ch.get("org_id") and ch.get("delta"):
            for rpl in compute_ripple(ch["org_id"], ch["delta"], org_map):
                rpl["character_id"] = ch["character_id"]
                rpl["character_name"] = ch.get("character_name")
                key = (rpl["character_id"], rpl["org_id"])
                if key not in ripple_index or abs(rpl["delta"]) > abs(ripple_index[key]["delta"]):
                    ripple_index[key] = rpl
    result["proposed_changes"] = result.get("proposed_changes", []) + list(ripple_index.values())

    return result


async def _reputation_for(db: AsyncSession, character_id: int) -> Reputation:
    """The character's reputation row, created on demand.

    apply-changes used to report "No reputation record" as an error and move on, so a change
    the GM had already reviewed and approved silently never landed. The ids are validated
    before any of this runs, so creating the row here is safe.
    """
    rep = (await db.execute(
        select(Reputation).where(Reputation.character_id == character_id)
    )).scalars().first()
    if rep is None:
        rep = Reputation(character_id=character_id)
        db.add(rep)
        await db.flush()
    return rep


@router.post("/apply-changes")
async def apply_world_changes(
    body: ApplyChangesRequest,
    db: AsyncSession = Depends(get_db),
    _: str = Depends(get_admin_token),
):
    """Apply a reviewed set of world-state changes (reputation, org standings).

    Character and org ids are checked up front: a bad id is a 422 with nothing applied, instead of
    a FK failure at commit after some changes were already reported as applied.
    """
    char_ids = {ch.character_id for ch in body.changes if ch.character_id is not None}
    org_ids = {ch.org_id for ch in body.changes if ch.type == "org_standing" and ch.org_id}
    active_by_char = dict((await db.execute(
        select(Character.id, Character.is_active).where(Character.id.in_(char_ids))
    )).all())
    found_chars = set(active_by_char)
    found_orgs = set((await db.execute(select(Organization.id).where(Organization.id.in_(org_ids)))).scalars())
    problems = [f"character {i} not found" for i in sorted(char_ids - found_chars)]
    problems += [f"organization {i} not found" for i in sorted(org_ids - found_orgs)]
    if problems:
        raise HTTPException(status_code=422, detail="; ".join(problems) + " -- nothing applied")

    applied = []
    errors = []
    # Stamp decay at the current campaign clock; logging a run no longer advances
    # time -- only the Downtime control moves the clock.
    tick = await current_tick(db)

    for ch in body.changes:
        try:
            if ch.type in ("street_cred", "notoriety"):
                rep = await _reputation_for(db, ch.character_id)
                # Street cred runs -20..+20 (a botched job can sink below 0); notoriety 0..20.
                clamp = clamp_street_cred if ch.type == "street_cred" else clamp_notoriety
                setattr(rep, ch.type, clamp((getattr(rep, ch.type) or 0) + ch.delta))
                applied.append({"desc": f"{ch.character_name or ch.character_id}: {ch.type} {ch.delta:+}", "reason": ch.reason})

            # Heat and PA build on their decayed value, then restart decay from now.
            elif ch.type == "public_awareness":
                rep = await _reputation_for(db, ch.character_id)
                pa_now = current_pa(rep.public_awareness, rep.pa_stamped_tick, tick, active_by_char[ch.character_id])
                rep.public_awareness = max(0, pa_now + ch.delta)
                rep.pa_updated_at = date.today()
                rep.pa_stamped_tick = tick
                applied.append({"desc": f"{ch.character_name or ch.character_id}: {ch.type} {ch.delta:+}", "reason": ch.reason})

            elif ch.type == "heat":
                rep = await _reputation_for(db, ch.character_id)
                heat_now = current_heat(rep.heat, rep.heat_stamped_tick, tick, active_by_char[ch.character_id])
                rep.heat = min(10, max(0, heat_now + ch.delta))
                rep.heat_updated_at = date.today()
                rep.heat_stamped_tick = tick
                applied.append({"desc": f"{ch.character_name or ch.character_id}: heat {ch.delta:+} -> {rep.heat}", "reason": ch.reason})

            elif ch.type == "org_standing":
                if not ch.org_id:
                    errors.append("org_id required for org_standing change")
                    continue
                # Affiliation weighting: a runner who belongs to this org (an org-linked contact with
                # no NPC record -- the gang/tribe/org itself) feels standing swings at 2x. npc_id NULL
                # keeps person-contacts who merely work for the org from triggering it.
                affiliated = await db.scalar(
                    select(func.count()).select_from(Contact).where(
                        Contact.owner_id == ch.character_id,
                        Contact.organization_id == ch.org_id,
                        Contact.npc_id.is_(None),
                    )
                )
                delta = ch.delta * 2 if affiliated else ch.delta
                result = await db.execute(
                    select(OrgStanding).where(
                        OrgStanding.character_id == ch.character_id,
                        OrgStanding.organization_id == ch.org_id,
                    )
                )
                standing = result.scalars().first()
                if standing:
                    standing.standing = max(-10, min(10, (standing.standing or 0) + delta))
                else:
                    standing = OrgStanding(
                        character_id=ch.character_id,
                        organization_id=ch.org_id,
                        standing=max(-10, min(10, delta)),
                        notes=ch.reason,
                    )
                    db.add(standing)
                standing.standings_updated_at = date.today()
                if ch.hidden is not None:
                    standing.known = not ch.hidden
                suffix = " (x2 affiliated)" if affiliated else ""
                if standing.known is False:
                    suffix += " (hidden)"
                applied.append({"desc": f"{ch.character_name or ch.character_id} <-> {ch.org_name or ch.org_id}: standing {delta:+}{suffix}", "reason": ch.reason})

            else:
                errors.append(f"Unknown change type: {ch.type}")
        except Exception as e:
            errors.append(f"Error on {ch.type} for char {ch.character_id}: {e}")

    await db.commit()
    return {"applied": applied, "errors": errors}


@router.get("/{log_id}", response_model=AdventureLogRead)
async def get_log(
    log_id: int,
    auth: dict = Depends(get_any_token),
    db: AsyncSession = Depends(get_db),
):
    log = await _get_or_404(db, log_id)
    data = AdventureLogRead.model_validate(log, from_attributes=True).model_dump()
    if not (auth.get("is_admin") and not auth.get("view_as_player")):
        data["gm_notes"] = None
        data["changes_applied"] = []
        data["changes_excluded"] = []
        # Tracked threads are GM bookkeeping (who's hunting whom, who sold out whom); the template
        # calls them GM-only.
        data["consequences_active"] = []
        # Inactive orgs, locations and NPCs are GM-concealed; don't name them through a run log.
        data["orgs_involved"] = [o for o in data["orgs_involved"] if o["is_active"]]
        data["locations_involved"] = [loc for loc in data["locations_involved"] if loc["is_active"]]
        data["participants"] = [p for p in data["participants"] if p["is_pc"] or p["is_active"]]
    return data


@router.patch("/{log_id}", response_model=AdventureLogRead)
async def update_log(
    log_id: int,
    body: AdventureLogUpdate,
    db: AsyncSession = Depends(get_db),
    _: str = Depends(get_admin_token),
):
    log = await _get_or_404(db, log_id)
    data = body.model_dump(exclude_unset=True, exclude={"participant_ids", "location_ids", "org_ids"})

    if "outcome_tags" in data:
        data["consequences_suggested"] = suggest(data["outcome_tags"])

    for field, value in data.items():
        if hasattr(log, field):
            setattr(log, field, value)

    try:
        await _resolve_relations(
            db, log,
            body.participant_ids if body.participant_ids is not None else None,
            body.location_ids if body.location_ids is not None else None,
            body.org_ids if body.org_ids is not None else None,
        )
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Adventure run number already exists") from exc
    return await _get_or_404(db, log.id)


@router.delete("/{log_id}", status_code=204)
async def delete_log(
    log_id: int,
    db: AsyncSession = Depends(get_db),
    _: str = Depends(get_admin_token),
):
    log = await _get_or_404(db, log_id)
    await db.delete(log)
    await db.commit()


@router.post("/{log_id}/refresh-consequences", response_model=AdventureLogRead)
async def refresh_consequences(
    log_id: int,
    db: AsyncSession = Depends(get_db),
    _: str = Depends(get_admin_token),
):
    """Regenerate consequence suggestions for an existing log."""
    log = await _get_or_404(db, log_id)
    log.consequences_suggested = suggest(log.outcome_tags or [])
    await db.commit()
    return await _get_or_404(db, log.id)


@router.put("/{log_id}/karma", response_model=AdventureLogRead)
async def set_run_karma(
    log_id: int,
    body: RunKarmaAwards,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_admin_view),
):
    """Record the Karma each runner earned on this run and put it on their sheets.

    The body replaces the run's awards. Each runner's sheet moves by the difference from what this
    run already gave them (same Good Karma / Karma Pool split as the Dossier's Add Karma), so
    sending it twice awards nothing more and a corrected number only moves the change. A runner
    left out keeps their earlier award. All or nothing: one runner who can't take a correction
    (Karma already spent) leaves every sheet and the run unchanged.
    """
    log = await _get_or_404(db, log_id)
    runners = {c.id: c for c in log.participants if c.is_pc}
    strangers = sorted(set(body.awards) - set(runners))
    if strangers:
        raise HTTPException(status_code=422, detail=f"Not a runner on this run: {strangers}")

    recorded = {int(k): v for k, v in (log.karma_awards or {}).items()}
    for char_id, karma in body.awards.items():
        await apply_karma_award(db, runners[char_id], karma - recorded.get(char_id, 0))
        recorded[char_id] = karma
    # JSON column: reassign a new dict rather than mutating the loaded one.
    log.karma_awards = {str(k): v for k, v in sorted(recorded.items()) if v}
    await db.commit()
    return await _get_or_404(db, log.id)
