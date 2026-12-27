from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.rules import (
    IST,
    MINUTES_PER_KM,
    can_cancel_order,
    check_allergens,
    check_budget,
    check_diet,
    check_restaurant_open,
    compute_cart_total,
    compute_order_status,
    effective_budget,
    estimate_eta_minutes,
    haversine_km,
    is_within_open_hours,
    normalize_allergen,
    normalize_allergens,
    requires_high_value_ack,
)

JAIN_DISH = {"name": "Jain Dal", "veg_type": "veg", "jain_friendly": True, "allergens": []}
VEG_DISH = {"name": "Masala Dosa", "veg_type": "veg", "jain_friendly": False, "allergens": []}
VEG_WITH_EGG_ALLERGEN = {"name": "Sneaky Cake", "veg_type": "veg", "jain_friendly": False, "allergens": ["egg"]}
EGG_DISH = {"name": "Egg Fried Rice", "veg_type": "egg", "jain_friendly": False, "allergens": ["egg"]}
NONVEG_DISH = {"name": "Chicken Biryani", "veg_type": "nonveg", "jain_friendly": False, "allergens": []}
MISSING_ALLERGEN_DISH = {"name": "Mystery Curry", "veg_type": "veg", "jain_friendly": False, "allergens": None}
PEANUT_DISH = {"name": "Peanut Chaat", "veg_type": "veg", "jain_friendly": False, "allergens": ["peanuts"]}
TREE_NUT_DISH = {"name": "Kaju Katli", "veg_type": "veg", "jain_friendly": True, "allergens": ["tree_nut"]}


class TestDietRules:
    def test_jain_allows_only_jain_friendly_veg(self):
        assert check_diet("jain", JAIN_DISH).ok is True
        assert check_diet("jain", VEG_DISH).ok is False
        assert check_diet("jain", EGG_DISH).ok is False
        assert check_diet("jain", NONVEG_DISH).ok is False
        # Defensive: even if jain_friendly were mis-flagged True on nonveg/egg, reject.
        assert check_diet("jain", {"name": "Bad", "veg_type": "egg", "jain_friendly": True}).ok is False

    def test_veg_allows_veg_without_egg_only(self):
        assert check_diet("veg", JAIN_DISH).ok is True
        assert check_diet("veg", VEG_DISH).ok is True
        assert check_diet("veg", VEG_WITH_EGG_ALLERGEN).ok is False
        assert check_diet("veg", EGG_DISH).ok is False
        assert check_diet("veg", NONVEG_DISH).ok is False

    def test_eggetarian_allows_veg_and_egg(self):
        assert check_diet("eggetarian", JAIN_DISH).ok is True
        assert check_diet("eggetarian", VEG_DISH).ok is True
        assert check_diet("eggetarian", EGG_DISH).ok is True
        assert check_diet("eggetarian", NONVEG_DISH).ok is False

    def test_nonveg_allows_all(self):
        assert check_diet("nonveg", JAIN_DISH).ok is True
        assert check_diet("nonveg", VEG_DISH).ok is True
        assert check_diet("nonveg", EGG_DISH).ok is True
        assert check_diet("nonveg", NONVEG_DISH).ok is True

    def test_invalid_or_missing_diet_fails_closed(self):
        assert check_diet(None, VEG_DISH).ok is False
        assert check_diet("keto", VEG_DISH).ok is False


class TestAllergenRules:
    def test_normalization(self):
        assert normalize_allergen("Peanuts") == "peanut"
        assert normalize_allergen("peanut") == "peanut"
        assert normalize_allergen("groundnuts") == "peanut"
        assert normalize_allergen("tree-nuts") == "tree_nut"
        assert normalize_allergen("Tree Nuts") == "tree_nut"
        assert normalize_allergen("prawns") == "shellfish"
        assert normalize_allergens(["Peanuts", "peanut", " Dairy "]) == ["peanut", "dairy"]

    def test_blocks_matching_allergen_across_plurals(self):
        res = check_allergens(["peanut"], PEANUT_DISH)
        assert res.ok is False
        assert res.code == "ALLERGEN_BLOCKED"

        res2 = check_allergens(["tree nuts"], TREE_NUT_DISH)
        assert res2.ok is False
        assert res2.code == "ALLERGEN_BLOCKED"

    def test_missing_dish_allergens_blocks_when_user_has_allergy(self):
        res = check_allergens(["peanut"], MISSING_ALLERGEN_DISH)
        assert res.ok is False
        assert res.code == "ALLERGEN_DATA_MISSING"

    def test_missing_dish_allergens_allowed_when_user_confirmed_no_allergies(self):
        assert check_allergens([], MISSING_ALLERGEN_DISH).ok is True

    def test_unknown_user_allergies_fails_closed(self):
        res = check_allergens(None, VEG_DISH)
        assert res.ok is False
        assert res.code == "ALLERGIES_UNKNOWN"

    def test_safe_dish_passes(self):
        assert check_allergens(["peanut", "shellfish"], VEG_DISH).ok is True


class TestBudgetAndHighValue:
    def test_effective_budget_precedence(self):
        assert effective_budget(300, 500) == 300
        assert effective_budget(None, 500) == 500
        assert effective_budget(None, None) is None

    def test_cart_total_no_fees(self):
        total = compute_cart_total([{"price": 250, "quantity": 2}, {"price": 100, "quantity": 1}])
        assert total == 600

    def test_budget_boundary(self):
        assert check_budget(300, 300).ok is True
        res = check_budget(301, 300)
        assert res.ok is False
        assert res.code == "BUDGET_EXCEEDED"

    def test_high_value_boundaries_2000_and_2001(self):
        assert requires_high_value_ack(1999) is False
        assert requires_high_value_ack(2000) is False
        assert requires_high_value_ack(2001) is True


class TestOpenHours:
    def test_regular_hours_ist(self):
        assert is_within_open_hours("10:00-23:00", datetime(2026, 12, 27, 9, 59, tzinfo=IST)) is False
        assert is_within_open_hours("10:00-23:00", datetime(2026, 12, 27, 10, 0, tzinfo=IST)) is True
        assert is_within_open_hours("10:00-23:00", datetime(2026, 12, 27, 22, 59, tzinfo=IST)) is True
        assert is_within_open_hours("10:00-23:00", datetime(2026, 12, 27, 23, 0, tzinfo=IST)) is False

    def test_overnight_hours_crossing_midnight(self):
        assert is_within_open_hours("18:00-02:00", datetime(2026, 12, 27, 17, 59, tzinfo=IST)) is False
        assert is_within_open_hours("18:00-02:00", datetime(2026, 12, 27, 18, 0, tzinfo=IST)) is True
        assert is_within_open_hours("18:00-02:00", datetime(2026, 12, 28, 0, 30, tzinfo=IST)) is True
        assert is_within_open_hours("18:00-02:00", datetime(2026, 12, 28, 1, 59, tzinfo=IST)) is True
        assert is_within_open_hours("18:00-02:00", datetime(2026, 12, 28, 2, 0, tzinfo=IST)) is False

    def test_converts_utc_to_ist(self):
        # 18:30 UTC == 00:00 IST next day (inside 18:00-02:00 IST)
        utc_dt = datetime(2026, 12, 27, 18, 30, tzinfo=timezone.utc)
        assert is_within_open_hours("18:00-02:00", utc_dt) is True
        assert is_within_open_hours("10:00-23:00", utc_dt) is False

    def test_is_open_flag_blocks_even_during_open_hours(self):
        rest = {"name": "Closed Cafe", "is_open": False, "open_hours": "10:00-23:00"}
        res = check_restaurant_open(rest, datetime(2026, 12, 27, 12, 0, tzinfo=IST))
        assert res.ok is False
        assert res.code == "RESTAURANT_CLOSED"

    def test_malformed_hours_fails_closed(self):
        assert is_within_open_hours("bad", datetime(2026, 12, 27, 12, 0, tzinfo=IST)) is False


class TestEtaAndOrderStatus:
    def test_zero_distance_eta_equals_prep(self):
        assert haversine_km(12.97, 77.59, 12.97, 77.59) == pytest.approx(0.0, abs=1e-6)
        assert estimate_eta_minutes(15, 12.97, 77.59, 12.97, 77.59) == 15

    def test_nonzero_distance_uses_documented_constant(self):
        dist = haversine_km(12.97, 77.59, 13.02, 77.59)
        assert 5.0 < dist < 6.0
        eta = estimate_eta_minutes(10, 12.97, 77.59, 13.02, 77.59)
        assert eta == pytest.approx(10 + dist * MINUTES_PER_KM, abs=1.0)

    def test_order_status_progression_and_cancel_window(self):
        t0 = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
        assert compute_order_status(t0, now=t0 + timedelta(seconds=10)) == "PLACED"
        assert can_cancel_order("PLACED") is True
        assert compute_order_status(t0, now=t0 + timedelta(seconds=45)) == "ACCEPTED"
        assert can_cancel_order("ACCEPTED") is True
        assert compute_order_status(t0, now=t0 + timedelta(seconds=120)) == "PREPARING"
        assert can_cancel_order("PREPARING") is False
        assert compute_order_status(t0, now=t0 + timedelta(seconds=360)) == "OUT_FOR_DELIVERY"
        assert can_cancel_order("OUT_FOR_DELIVERY") is False
        assert compute_order_status(t0, now=t0 + timedelta(seconds=700)) == "DELIVERED"
        assert can_cancel_order("DELIVERED") is False
        assert compute_order_status(t0, cancelled_at=t0 + timedelta(seconds=5), now=t0 + timedelta(seconds=700)) == "CANCELLED"
