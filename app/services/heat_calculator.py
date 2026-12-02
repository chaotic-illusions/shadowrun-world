"""
Heat and faction standing calculator for completed runs.

Heat (0-10) represents the team's exposure after a run -- attention drawn from
corps, law enforcement, and the shadows.  It is a party-level value stored on
the AdventureLog and is computed deterministically from run parameters.

Heat scale:
  0        = Neutral   (baseline, no exposure)
  1-2      = Noticed   (low heat, half-life 7 days)
  3-4      = Flagged   (moderate, half-life 10 days)
  5-6      = Wanted    (high, half-life 16 days)
  7-8      = Hot       (very high, half-life 21 days)
  9-10     = Nova Hot  (extreme, half-life 30 days)

Org standings never decay: they change only when a run changes them.

Faction ripple: a standing change with org X propagates (at reduced magnitude)
to X's documented allies and enemies.
"""
from __future__ import annotations
import math
from datetime import date

# -- Heat inputs --------------------------------------------------------------

OUTCOME_HEAT: dict[str, int] = {
    "success":          2,
    "partial_success":  2,
    "failure":          1,   # failed run = lower profile
    "critical_failure": 3,   # something went very wrong publicly
    "abandoned":        1,
    "incidental":       1,   # the runners were caught in it, not behind it
}

TAG_HEAT: dict[str, int] = {
    "witnesses":         1,
    "collateral_damage": 2,
    "public_scene":      2,
    "media_attention":   3,
    "casualties":        1,
    "wetwork":           1,
    "assassination":     1,
    "magic_use":         1,
    "vehicle_chase":     1,
    "data_theft":        0,
    "extraction":        0,
    "bribery":           0,
    "false_flag":        0,
}

ORG_TYPE_HEAT: dict[str, int] = {
    "megacorp":             1,
    "government":           1,
    "nation-state":         1,
    "political organization": 1,
    "security contractor":  0,
    "syndicate":            0,
    "corporation":          0,
    "gang":                 0,
    "fixer_network":        0,
    "cult":                 0,
    "other":                0,
}

# -- Threshold tables ---------------------------------------------------------

# (lo, hi, label) -- inclusive bounds
HEAT_THRESHOLDS: list[tuple[int, int, str]] = [
    (0,  0, "Neutral"),
    (1,  2, "Noticed"),
    (3,  4, "Flagged"),
    (5,  6, "Wanted"),
    (7,  8, "Hot"),
    (9, 10, "Nova Hot"),
]

# Half-life in days per heat tier (used for decay)
HEAT_HALF_LIVES: list[tuple[int, int, float]] = [
    (0,  0, float('inf')),  # Neutral never decays (already 0)
    (1,  2, 7.0),            # Noticed
    (3,  4, 10.0),           # Flagged
    (5,  6, 16.0),           # Wanted
    (7,  8, 21.0),           # Hot
    (9, 10, 30.0),           # Nova Hot
]

STANDING_TIERS: list[tuple[int, int, str]] = [
    (-10, -7, "hostile"),
    ( -6, -3, "unfriendly"),
    ( -2,  2, "neutral"),
    (  3,  6, "friendly"),
    (  7, 10, "allied"),
]

# -- Reputation tier tables ----------------------------------------------------
# Two separate scales. Street cred (-20 to +20) is professional reputation: how reliable the
# shadows think a runner is. Notoriety (0-20) is infamy: what makes Johnsons and other runners
# wary. A botched job costs street cred; a massacre earns notoriety.

STREET_CRED_MIN, STREET_CRED_MAX = -20, 20
NOTORIETY_MAX = 20

STREET_CRED_TIERS: list[tuple[int, int, str]] = [
    (-20, -20, "Blacklisted"),
    (-19, -17, "Caustic"),
    (-16, -14, "Liability"),
    (-13, -11, "Unreliable"),
    (-10,  -7, "Careless"),
    ( -6,  -4, "Sloppy"),
    ( -3,  -1, "Shaky"),
    (  0,   0, "Nobody"),
    (  1,   3, "Tested"),
    (  4,   6, "Proven"),
    (  7,  10, "Seasoned"),
    ( 11,  13, "Dependable"),
    ( 14,  16, "Professional"),
    ( 17,  19, "Trusted"),
    ( 20,  20, "Legend"),
]

NOTORIETY_TIERS: list[tuple[int, int, str]] = [
    ( 0,  0, "None"),
    ( 1,  4, "Questionable"),
    ( 5,  8, "Shady"),
    ( 9, 12, "Dirty"),
    (13, 15, "Dangerous"),
    (16, 18, "Feared"),
    (19, 19, "Pariah"),
    (20, 20, "Infamous"),
]

# The team's street cred is the average of its active runners'. Positive tiers keep the team
# wording; negative tiers share the runner labels.
TEAM_STREET_CRED_TIERS: list[tuple[int, int, str]] = [
    (-20, -20, "Blacklisted"),
    (-19, -17, "Caustic"),
    (-16, -14, "Liability"),
    (-13, -11, "Unreliable"),
    (-10,  -7, "Careless"),
    ( -6,  -4, "Sloppy"),
    ( -3,  -1, "Shaky"),
    (  0,   0, "Unknown"),
    (  1,   3, "Amateur"),
    (  4,   6, "Proven"),
    (  7,  10, "Experienced"),
    ( 11,  13, "Dependable"),
    ( 14,  16, "Professional"),
    ( 17,  20, "Trusted"),
]

PA_TIERS: list[tuple[int, int, str]] = [
    ( 0,  0, "Shadow"),
    ( 1,  3, "Seen"),
    ( 4,  7, "Recognized"),
    ( 8, 12, "In the Spotlight"),
    (13, 99, "Burned"),
]

# Half-life in days per PA tier -- media and public attention fades over time
PA_HALF_LIVES: list[tuple[int, int, float]] = [
    ( 0,  0, float('inf')),  # Shadow -- nothing to decay
    ( 1,  3, 10.0),           # Seen -- news cycle moves on quickly
    ( 4,  7, 14.0),           # Recognized
    ( 8, 12, 21.0),           # In the Spotlight
    (13, 99, 30.0),           # Burned -- hard to shake but fades eventually
]

# -- Ripple parameters --------------------------------------------------------

RIPPLE_FACTOR = 0.4   # fraction of original delta applied to adjacent orgs
RIPPLE_CAP    = 2     # maximum ripple magnitude in either direction

# Inactive PCs who are "lying low" shed heat/PA twice as fast.
LYING_LOW_DECAY_ACCEL = 2.0


# -- Public API ---------------------------------------------------------------

def heat_label(heat: int) -> str:
    for lo, hi, label in HEAT_THRESHOLDS:
        if lo <= heat <= hi:
            return label
    return "Nova Hot"


def standing_label(standing: int) -> str:
    for lo, hi, label in STANDING_TIERS:
        if lo <= standing <= hi:
            return label
    return "neutral"


def _tier(value: int, tiers: list[tuple[int, int, str]]) -> str:
    for lo, hi, label in tiers:
        if lo <= value <= hi:
            return label
    raise ValueError(f"{value} is outside every tier")


def clamp_street_cred(value: int) -> int:
    return max(STREET_CRED_MIN, min(STREET_CRED_MAX, value))


def clamp_notoriety(value: int) -> int:
    return max(0, min(NOTORIETY_MAX, value))


def street_cred_label(street_cred: int) -> str:
    return _tier(clamp_street_cred(street_cred), STREET_CRED_TIERS)


def notoriety_label(notoriety: int) -> str:
    return _tier(clamp_notoriety(notoriety), NOTORIETY_TIERS)


def team_street_cred_label(score: int) -> str:
    return _tier(clamp_street_cred(score), TEAM_STREET_CRED_TIERS)


def pa_label(pa: int) -> str:
    for lo, hi, label in PA_TIERS:
        if lo <= pa <= hi:
            return label
    return "Burned"


def _pa_half_life(pa: int) -> float:
    """Return the decay half-life in days for a given PA value."""
    for lo, hi, hl in PA_HALF_LIVES:
        if lo <= pa <= hi:
            return hl
    return 30.0


def decay_pa(pa: int, elapsed: int, accel: float = 1.0) -> float:
    """
    Return the decayed public awareness value (float).
    elapsed  : ticks since PA was last changed (use current_tick - pa_stamped_tick).
    accel > 1.0 compresses the half-life (faster decay, e.g. lying-low runners).
    """
    if pa <= 0 or elapsed <= 0:
        return max(0.0, float(pa))
    hl = _pa_half_life(pa) / max(accel, 1.0)
    if math.isinf(hl):
        return float(pa)
    return pa * math.exp(-math.log(2) * elapsed / hl)


def _half_life(heat: int) -> float:
    """Return the decay half-life in days for a given heat value."""
    for lo, hi, hl in HEAT_HALF_LIVES:
        if lo <= heat <= hi:
            return hl
    return 30.0


def decay_heat(heat: int, days_ago: int, accel: float = 1.0) -> float:
    """
    Return the decayed heat value (float).
    elapsed  : ticks since heat was last changed (use current_tick - heat_stamped_tick).
    accel > 1.0 compresses the half-life (faster decay, e.g. lying-low runners).
    """
    if heat <= 0 or days_ago <= 0:
        return max(0.0, float(heat))
    hl = _half_life(heat) / max(accel, 1.0)
    if math.isinf(hl):
        return float(heat)
    return heat * math.exp(-math.log(2) * days_ago / hl)


def current_heat(heat: int | None, stamped_tick: int | None, tick: int, active: bool = True) -> int:
    """Heat as it stands at `tick`: the stored value decayed since it was stamped, rounded.

    The stored value is only the heat at its stamp; every reader and every new change works
    from this decayed value, never the stored one.
    """
    accel = 1.0 if active else LYING_LOW_DECAY_ACCEL
    return max(0, round(decay_heat(heat or 0, tick - (stamped_tick or 0), accel)))


def current_pa(pa: int | None, stamped_tick: int | None, tick: int, active: bool = True) -> int:
    """Public awareness as it stands at `tick` (see current_heat)."""
    accel = 1.0 if active else LYING_LOW_DECAY_ACCEL
    return max(0, round(decay_pa(pa or 0, tick - (stamped_tick or 0), accel)))


def compute_heat(
    outcome: str | None,
    outcome_tags: list[str] | None,
    employer_tier: int | None = None,
    employer_org_type: str | None = None,
) -> int:
    """
    Compute a heat value (0-10) for a completed run.

    Parameters
    ----------
    outcome        : SR outcome string (success / partial_success / etc.)
    outcome_tags   : list of consequence tags from the log
    employer_tier  : org tier of the hiring party (1-6), if known
    employer_org_type : org_type string of the hiring party, if known
    """
    base = OUTCOME_HEAT.get(outcome or "", 2)
    tag_bonus = sum(TAG_HEAT.get(t, 0) for t in (outcome_tags or []))

    tier_bonus = 0
    if employer_tier:
        if employer_tier >= 6:
            tier_bonus = 3
        elif employer_tier >= 5:
            tier_bonus = 2
        elif employer_tier >= 3:
            tier_bonus = 1

    type_bonus = ORG_TYPE_HEAT.get(employer_org_type or "", 0)

    return min(10, max(0, base + tag_bonus + tier_bonus + type_bonus))


def compute_ripple(
    org_id: int,
    delta: int,
    org_map: dict[int, dict],
) -> list[dict]:
    """
    Given an org_id and a standing delta for some character, return proposed
    ripple changes to that org's allies and enemies.

    org_map : {org_id: {"name": str, "ally_ids": [...], "enemy_ids": [...]}}

    Returns a list of dicts compatible with the ChangeItem schema:
        {type, character_id, character_name, delta, org_id, org_name, reason, ripple}
    The caller must fill in character_id / character_name before returning to client.
    """
    org = org_map.get(org_id)
    if not org or delta == 0:
        return []

    ripple_mag = min(RIPPLE_CAP, max(1, round(abs(delta) * RIPPLE_FACTOR)))
    items = []

    for ally_id in (org.get("ally_ids") or []):
        ally = org_map.get(ally_id)
        items.append({
            "type":     "org_standing",
            "delta":    ripple_mag if delta > 0 else -ripple_mag,
            "org_id":   ally_id,
            "org_name": ally["name"] if ally else str(ally_id),
            "reason":   (
                f"Faction ripple: {org['name']} ally "
                f"(standing changed by {delta:+})"
            ),
            "ripple":   True,
        })

    for enemy_id in (org.get("enemy_ids") or []):
        enemy = org_map.get(enemy_id)
        items.append({
            "type":     "org_standing",
            "delta":    -ripple_mag if delta > 0 else ripple_mag,
            "org_id":   enemy_id,
            "org_name": enemy["name"] if enemy else str(enemy_id),
            "reason":   (
                f"Faction ripple: {org['name']} rival "
                f"(standing changed by {delta:+})"
            ),
            "ripple":   True,
        })

    return items
