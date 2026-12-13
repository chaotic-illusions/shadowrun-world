"""docs/ai_parser_reference.md is loaded into the narrative parser's prompt at runtime, so its decay
figures must match the code's half-life tables."""
import re
from pathlib import Path

from app.services.heat_calculator import HEAT_HALF_LIVES, PA_HALF_LIVES

DOC = (Path(__file__).resolve().parents[1] / "docs" / "ai_parser_reference.md").read_text(encoding="utf-8")


def _days(lo: int, table) -> int:
    return int(next(hl for a, _b, hl in table if a == lo))


def test_public_awareness_half_lives_match_the_code():
    m = re.search(r"half-life (\d+) days at Seen, up to (\d+) days at Burned", DOC)
    assert m, "PA half-life sentence not found"
    assert (int(m[1]), int(m[2])) == (_days(1, PA_HALF_LIVES), _days(13, PA_HALF_LIVES))


def test_heat_half_lives_match_the_code():
    m = re.search(r"half-life of (\d+) days \(Noticed\) up to (\d+) days \(Nova Hot\)", DOC)
    assert m, "heat half-life sentence not found"
    assert (int(m[1]), int(m[2])) == (_days(1, HEAT_HALF_LIVES), _days(9, HEAT_HALF_LIVES))


def test_standings_are_not_described_as_decaying():
    assert "drifts back toward 0" not in DOC
