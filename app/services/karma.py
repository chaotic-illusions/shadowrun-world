"""Karma awards (SR2 p.190): shared by the Dossier's Add Karma and a run's Karma awards."""
from fastapi import HTTPException
from sqlalchemy import func, update as sql_update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character import Character


def karma_split(earned: int, karma: int) -> tuple[int, int]:
    """(Good Karma change, Karma Pool change) for awarding ``karma`` on top of ``earned``.

    1 point in every 10 earned goes to the Karma Pool. Counting against the running total rounds
    in favor of Good Karma and keeps small awards from losing their Pool share. A negative award
    takes Karma back and the Pool loses any point the total no longer reaches.
    """
    pool = (earned + karma) // 10 - earned // 10
    return karma - pool, pool


async def apply_karma_award(db: AsyncSession, char: Character, karma: int) -> None:
    """Award (or, negative, take back) Karma on ``char`` inside the caller's transaction.

    Raises 422 when a take-back would dip into Karma already spent, and 409 when the character's
    Karma changed underneath (the UPDATE is guarded on the total the split was computed from).
    The caller commits.
    """
    if not karma:
        return
    earned = char.karma_earned or 0
    good_change, pool_change = karma_split(earned, karma)
    if earned + karma < 0 or (char.good_karma or 0) + good_change < 0:
        raise HTTPException(
            status_code=422,
            detail=f"{char.name}: only unspent awarded Karma can be taken back",
        )
    result = await db.execute(
        sql_update(Character).where(Character.id == char.id, Character.karma_earned == earned).values(
            karma_earned=earned + karma,
            # A Pool point already donated can't be taken back; the Pool stops at 0.
            karma_pool=func.max(Character.karma_pool + pool_change, 0),
            good_karma=Character.good_karma + good_change,
            version=Character.version + 1,  # keep the optimistic lock honest for concurrent PATCHes
        ).execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        raise HTTPException(status_code=409, detail=f"{char.name}: Karma changed at the same time -- reload and try again")
