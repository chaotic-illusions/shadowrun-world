"""rename_increase_reflexes_spells

The three Increase Reflexes spells were catalogued by their level line alone ("+1 Initiative Die",
"+2 Initiative Dice", "+3 Initiative Dice"), so the spell picker showed them without the spell's
name. They are now "Increase Reflexes +1/+2/+3". A known spell is matched to the catalog by name,
and a Specific Spell Focus to its spell by name, so rename them on every character: known spells,
the saved chargen wizard state, and Specific Spell Foci bonded to one of them.

Revision ID: e2b8d4f1a637
Revises: a6c3e9f2d817
Create Date: 2026-12-16 00:00:00.000000
"""
import json
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e2b8d4f1a637"
down_revision: Union[str, None] = "a6c3e9f2d817"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

RENAMES = {
    "+1 Initiative Die": "Increase Reflexes +1",
    "+2 Initiative Dice": "Increase Reflexes +2",
    "+3 Initiative Dice": "Increase Reflexes +3",
}


def _rename(spells, names) -> bool:
    changed = False
    for spell in spells if isinstance(spells, list) else []:
        if isinstance(spell, dict) and spell.get("name") in names:
            spell["name"] = names[spell["name"]]
            changed = True
    return changed


def _rename_foci(gear, names) -> bool:
    # Play-sheet foci keep the spell in `target`; chargen foci keep typed text in `applies`.
    lower = {old.lower(): new for old, new in names.items()}
    changed = False
    foci = gear.get("foci") if isinstance(gear, dict) else None
    for focus in foci if isinstance(foci, list) else []:
        if not isinstance(focus, dict) or (focus.get("n") or focus.get("type")) != "Specific Spell Focus":
            continue
        for key in ("target", "applies"):
            new = lower.get(str(focus.get(key) or "").strip().lower())
            if new:
                focus[key] = new
                changed = True
    return changed


def _load(raw):
    try:
        return json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return None


def _apply(names) -> None:
    bind = op.get_bind()
    rows = bind.execute(sa.text("SELECT id, spells, chargen_state, gear FROM characters")).fetchall()
    for char_id, spells_raw, state_raw, gear_raw in rows:
        spells, state, gear = _load(spells_raw), _load(state_raw), _load(gear_raw)
        if _rename(spells, names):
            bind.execute(sa.text("UPDATE characters SET spells = :v WHERE id = :id"),
                         {"v": json.dumps(spells), "id": char_id})
        if isinstance(state, dict) and (_rename(state.get("spells"), names) | _rename_foci(state, names)):
            bind.execute(sa.text("UPDATE characters SET chargen_state = :v WHERE id = :id"),
                         {"v": json.dumps(state), "id": char_id})
        if _rename_foci(gear, names):
            bind.execute(sa.text("UPDATE characters SET gear = :v WHERE id = :id"),
                         {"v": json.dumps(gear), "id": char_id})


def upgrade() -> None:
    _apply(RENAMES)


def downgrade() -> None:
    _apply({new: old for old, new in RENAMES.items()})
