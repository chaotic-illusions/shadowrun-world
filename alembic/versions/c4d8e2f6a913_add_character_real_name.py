"""add_character_real_name

Characters get a real name separate from the name the world knows them by: characters.first_name,
last_name and real_name_known. `name` stays the alias (or the full name of someone with none); once
real_name_known is set every page shows "First 'Alias' Last". Backfills existing data:

- A runner's legal name moves out of the builder's chargen_state.identity.name: the last word
  becomes last_name, the rest first_name (a single word is a first name). Hidden to start, as it
  was -- only the GM and the runner's player saw it.
- An NPC named "First 'Alias' Last" is split into its parts, and its contact rows take the alias.
  These were already shown to everyone that way, so they start known.

Revision ID: c4d8e2f6a913
Revises: e8b2f4a6c013
Create Date: 2026-12-04 00:00:00.000000
"""
import json
import re
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c4d8e2f6a913"
down_revision: Union[str, None] = "e8b2f4a6c013"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# "Det. Amos 'Periscope' Pruitt" -> ("Det. Amos", "Periscope", "Pruitt"). Needs a space on both sides
# of the quoted alias, so "Moira O'Toole" and "Cap'n Kluge" don't match.
_PACKED = re.compile(r"""^(.+?) (['"])([^'"]+)\2 (.+)$""")


def _split_legal(full: str) -> tuple[str | None, str | None]:
    words = full.split()
    if not words:
        return None, None
    if len(words) == 1:
        return words[0], None
    return " ".join(words[:-1]), words[-1]


def upgrade() -> None:
    bind = op.get_bind()
    # The app's startup guard (_ensure_character_real_name_columns) may have added them already.
    columns = {c["name"] for c in sa.inspect(bind).get_columns("characters")}
    if "first_name" not in columns:
        op.add_column("characters", sa.Column("first_name", sa.String(length=100), nullable=True))
    if "last_name" not in columns:
        op.add_column("characters", sa.Column("last_name", sa.String(length=100), nullable=True))
    if "real_name_known" not in columns:
        op.add_column("characters", sa.Column("real_name_known", sa.Boolean(), nullable=False,
                                              server_default=sa.false()))

    rows = bind.execute(sa.text(
        "SELECT id, name, is_pc, chargen_state FROM characters "
        "WHERE first_name IS NULL AND last_name IS NULL"
    )).fetchall()
    for char_id, name, is_pc, chargen_state in rows:
        if is_pc:
            try:
                state = json.loads(chargen_state) if isinstance(chargen_state, str) else (chargen_state or {})
            except ValueError:
                continue
            legal = ((state or {}).get("identity") or {}).get("name") if isinstance(state, dict) else None
            first, last = _split_legal(legal or "") if isinstance(legal, str) else (None, None)
            if first or last:
                bind.execute(sa.text("UPDATE characters SET first_name = :f, last_name = :l WHERE id = :id"),
                             {"f": first, "l": last, "id": char_id})
            continue
        match = _PACKED.match((name or "").strip())
        if not match:
            continue
        first, alias, last = match.group(1).strip(), match.group(3).strip(), match.group(4).strip()
        bind.execute(sa.text(
            "UPDATE characters SET name = :alias, first_name = :f, last_name = :l, real_name_known = 1 "
            "WHERE id = :id"), {"alias": alias, "f": first, "l": last, "id": char_id})
        bind.execute(sa.text("UPDATE contacts SET name = :alias WHERE npc_id = :id AND name = :old"),
                     {"alias": alias, "id": char_id, "old": name})


def downgrade() -> None:
    # Nothing a player can see may gain a hidden real name, and no real name is lost:
    # - an NPC whose real name the players know goes back to the packed "First 'Alias' Last" name
    #   (its contact rows too);
    # - an NPC whose real name is still hidden keeps its alias, and the real name moves into its
    #   GM-only notes;
    # - a runner's real name goes back to chargen_state.identity.name, where the builder kept it.
    bind = op.get_bind()
    rows = bind.execute(sa.text(
        "SELECT id, name, first_name, last_name, real_name_known, is_pc, notes, chargen_state FROM characters "
        "WHERE first_name IS NOT NULL OR last_name IS NOT NULL"
    )).fetchall()
    for char_id, name, first, last, known, is_pc, notes, cg in rows:
        real = " ".join(p for p in ((first or "").strip(), (last or "").strip()) if p)
        if not real:
            continue
        if is_pc:
            state = cg if isinstance(cg, dict) else json.loads(cg or "{}")
            if isinstance(state, dict) and state:
                state["identity"] = {**(state.get("identity") or {}), "name": real}
                bind.execute(sa.text("UPDATE characters SET chargen_state = :cg WHERE id = :id"),
                             {"cg": json.dumps(state), "id": char_id})
        elif known:
            packed = " ".join(p for p in ((first or "").strip(), f"'{name}'", (last or "").strip()) if p)
            bind.execute(sa.text("UPDATE characters SET name = :n WHERE id = :id"), {"n": packed, "id": char_id})
            bind.execute(sa.text("UPDATE contacts SET name = :n WHERE npc_id = :id AND name = :old"),
                         {"n": packed, "id": char_id, "old": name})
        else:
            note = f"Real name (hidden from players): {real}"
            bind.execute(sa.text("UPDATE characters SET notes = :n WHERE id = :id"),
                         {"n": f"{notes}\n\n{note}" if (notes or "").strip() else note, "id": char_id})
    with op.batch_alter_table("characters") as batch_op:
        batch_op.drop_column("real_name_known")
        batch_op.drop_column("last_name")
        batch_op.drop_column("first_name")
