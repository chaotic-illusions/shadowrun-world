"""Tests for the heat calculator and reputation decay system."""
import math
import pytest
from app.services.heat_calculator import (
    heat_label, standing_label, street_cred_label, notoriety_label, team_street_cred_label, pa_label,
    compute_heat, compute_ripple,
    decay_heat, decay_pa, current_heat, current_pa,
    LYING_LOW_DECAY_ACCEL,
)


# -- Label functions ----------------------------------------------------------

class TestHeatLabel:
    def test_neutral(self):
        assert heat_label(0) == "Neutral"

    def test_noticed(self):
        assert heat_label(1) == "Noticed"
        assert heat_label(2) == "Noticed"

    def test_nova_hot(self):
        assert heat_label(9) == "Nova Hot"
        assert heat_label(10) == "Nova Hot"

    def test_out_of_range(self):
        assert heat_label(15) == "Nova Hot"


class TestStandingLabel:
    def test_neutral_range(self):
        for v in (-2, -1, 0, 1, 2):
            assert standing_label(v) == "neutral"

    def test_hostile(self):
        assert standing_label(-10) == "hostile"
        assert standing_label(-7) == "hostile"

    def test_allied(self):
        assert standing_label(10) == "allied"
        assert standing_label(7) == "allied"


class TestRepLabels:
    def test_street_cred_runs_both_ways_from_nobody(self):
        assert street_cred_label(0) == "Nobody"
        assert [street_cred_label(v) for v in (1, 4, 7, 11, 14, 17, 20)] == [
            "Tested", "Proven", "Seasoned", "Dependable", "Professional", "Trusted", "Legend"]
        assert [street_cred_label(v) for v in (-1, -4, -7, -11, -14, -17, -20)] == [
            "Shaky", "Sloppy", "Careless", "Unreliable", "Liability", "Caustic", "Blacklisted"]

    def test_every_value_has_a_label_and_out_of_range_clamps(self):
        for v in range(-20, 21):
            assert street_cred_label(v) and team_street_cred_label(v)
        for v in range(0, 21):
            assert notoriety_label(v)
        assert street_cred_label(-35) == "Blacklisted" and street_cred_label(35) == "Legend"
        assert notoriety_label(50) == "Infamous"

    def test_notoriety_is_its_own_scale(self):
        assert notoriety_label(0) == "None"
        assert [notoriety_label(v) for v in (1, 5, 9, 13, 16, 19, 20)] == [
            "Questionable", "Shady", "Dirty", "Dangerous", "Feared", "Pariah", "Infamous"]

    def test_team_labels(self):
        assert team_street_cred_label(0) == "Unknown"
        assert team_street_cred_label(2) == "Amateur"
        assert team_street_cred_label(-2) == "Shaky"

    def test_pa_shadow(self):
        assert pa_label(0) == "Shadow"

    def test_pa_burned(self):
        assert pa_label(15) == "Burned"


# -- compute_heat -------------------------------------------------------------

class TestComputeHeat:
    def test_clean_success(self):
        h = compute_heat("success", [])
        assert 0 <= h <= 10
        assert h == 2  # base for success

    def test_loud_run(self):
        h = compute_heat("success", ["witnesses", "collateral_damage", "media_attention"])
        assert h > 2  # tags add heat

    def test_capped_at_10(self):
        h = compute_heat("critical_failure", [
            "witnesses", "collateral_damage", "public_scene",
            "media_attention", "casualties",
        ], employer_tier=6)
        assert h == 10

    def test_employer_tier_bonus(self):
        low = compute_heat("success", [], employer_tier=1)
        high = compute_heat("success", [], employer_tier=6)
        assert high > low

    def test_unknown_outcome(self):
        h = compute_heat("something_weird", [])
        assert h == 2  # defaults to base of 2


# -- Decay functions ----------------------------------------------------------

class TestDecayHeat:
    def test_no_decay_at_zero(self):
        assert decay_heat(0, 100) == 0.0

    def test_no_decay_at_zero_elapsed(self):
        assert decay_heat(5, 0) == 5.0

    def test_decays_over_time(self):
        original = 5
        decayed = decay_heat(original, 14)
        assert 0 < decayed < original

    def test_accelerated_decay(self):
        normal = decay_heat(5, 10, accel=1.0)
        fast = decay_heat(5, 10, accel=LYING_LOW_DECAY_ACCEL)
        assert fast < normal


class TestDecayPA:
    def test_shadow_unchanged(self):
        assert decay_pa(0, 100) == 0.0

    def test_decays(self):
        assert 0 < decay_pa(5, 14) < 5

    def test_accelerated(self):
        normal = decay_pa(5, 10, accel=1.0)
        fast = decay_pa(5, 10, accel=2.0)
        assert fast < normal


class TestCurrentValues:
    def test_current_heat_is_rounded_decayed_value(self):
        # Heat 3 stamped at tick 1, 14 days later at a 10-day half-life -> 1.14 -> 1
        assert current_heat(3, 1, 15) == 1

    def test_current_heat_unstamped_elapsed_zero(self):
        assert current_heat(4, 10, 10) == 4

    def test_inactive_decays_faster(self):
        assert current_heat(6, 0, 14, active=False) < current_heat(6, 0, 14, active=True)

    def test_none_fields_read_as_zero(self):
        assert current_heat(None, None, 5) == 0
        assert current_pa(None, None, 5) == 0

    def test_current_pa(self):
        assert current_pa(2, 1, 11) == 1  # one 10-day half-life
        assert current_pa(2, 1, 41) == 0  # four half-lives -> 0.125


# -- Faction ripple -----------------------------------------------------------

class TestComputeRipple:
    @pytest.fixture
    def org_map(self):
        return {
            1: {"name": "Ares", "ally_ids": [2], "enemy_ids": [3]},
            2: {"name": "Knight Errant", "ally_ids": [1], "enemy_ids": []},
            3: {"name": "Shadowrunners Local", "ally_ids": [], "enemy_ids": [1]},
        }

    def test_basic_ripple(self, org_map):
        results = compute_ripple(1, +3, org_map)
        assert len(results) == 2

        ally_change = next(r for r in results if r["org_id"] == 2)
        assert ally_change["delta"] > 0  # ally gets positive ripple

        enemy_change = next(r for r in results if r["org_id"] == 3)
        assert enemy_change["delta"] < 0  # enemy gets negative ripple

    def test_no_ripple_for_zero_delta(self, org_map):
        assert compute_ripple(1, 0, org_map) == []

    def test_unknown_org(self, org_map):
        assert compute_ripple(999, 3, org_map) == []

    def test_negative_delta_reverses(self, org_map):
        results = compute_ripple(1, -3, org_map)
        ally_change = next(r for r in results if r["org_id"] == 2)
        assert ally_change["delta"] < 0  # ally takes negative hit too
