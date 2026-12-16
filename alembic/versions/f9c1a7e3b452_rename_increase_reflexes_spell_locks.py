"""rename_increase_reflexes_spell_locks

Follow-up to e2b8d4f1a637, which renamed the Increase Reflexes spells on known spells and Specific
Spell Foci but missed Spell Locks. A Spell Lock also binds to a known spell by its exact name
(play sheet `target`, chargen `applies`), so a lock still naming "+3 Initiative Dice" no longer
matches the spell it holds. Rename those bindings too.

Revision ID: f9c1a7e3b452
Revises: e2b8d4f1a637
Create Date: 2026-12-16 00:00:00.000000
"""
import json
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f9c1a7e3b452"
down_revision: Union[str, None] = "e2b8d4f1a637"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

RENAMES = {
    "+1 Initiative Die": "Increase Reflexes +1",
    "+2 Initiative Dice": "Increase Reflexes +2",
    "+3 Initiative Dice": "Increase Reflexes +3",
}


def _rename_locks(holder, names) -> bool:
    lower = {old.lower(): new for old, new in names.items()}
    changed = False
    foci = holder.get("foci") if isinstance(holder, dict) else None
    for focus in foci if isinstance(foci, list) else []:
        if not isinstance(focus, dict) or (focus.get("n") or focus.get("type")) != "Spell Lock":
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
    rows = bind.execute(sa.text("SELECT id, chargen_state, gear FROM characters")).fetchall()
    for char_id, state_raw, gear_raw in rows:
        state, gear = _load(state_raw), _load(gear_raw)
        if _rename_locks(state, names):
            bind.execute(sa.text("UPDATE characters SET chargen_state = :v WHERE id = :id"),
                         {"v": json.dumps(state), "id": char_id})
        if _rename_locks(gear, names):
            bind.execute(sa.text("UPDATE characters SET gear = :v WHERE id = :id"),
                         {"v": json.dumps(gear), "id": char_id})


def upgrade() -> None:
    _apply(RENAMES)


def downgrade() -> None:
    _apply({new: old for old, new in RENAMES.items()})
