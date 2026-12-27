from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime, time, timezone
from typing import Iterable, Mapping, Sequence
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

# Documented ETA constant: average urban Indian delivery speed ~15 km/h including stops/signals.
MINUTES_PER_KM: float = 4.0

# High-value order threshold in INR (strictly above this value requires extra confirmation).
HIGH_VALUE_THRESHOLD: int = 2000

VALID_DIETS: frozenset[str] = frozenset({"jain", "veg", "eggetarian", "nonveg"})

# Order lifecycle stages ordered from placement to delivery.
ORDER_STAGES: tuple[str, ...] = (
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
)
CANCELLABLE_STATUSES: frozenset[str] = frozenset({"PLACED", "ACCEPTED"})

# Elapsed seconds thresholds since placed_at for simulated live order progression.
STAGE_THRESHOLDS_SECONDS: tuple[tuple[int, str], ...] = (
    (600, "DELIVERED"),
    (300, "OUT_FOR_DELIVERY"),
    (90, "PREPARING"),
    (30, "ACCEPTED"),
    (0, "PLACED"),
)

# Canonical allergen normalization map (singular/plural/common aliases).
_ALLERGEN_ALIASES: dict[str, str] = {
    "peanut": "peanut",
    "peanuts": "peanut",
    "groundnut": "peanut",
    "groundnuts": "peanut",
    "tree_nut": "tree_nut",
    "tree_nuts": "tree_nut",
    "treenut": "tree_nut",
    "treenuts": "tree_nut",
    "nut": "tree_nut",
    "nuts": "tree_nut",
    "almond": "tree_nut",
    "almonds": "tree_nut",
    "cashew": "tree_nut",
    "cashews": "tree_nut",
    "walnut": "tree_nut",
    "walnuts": "tree_nut",
    "pistachio": "tree_nut",
    "pistachios": "tree_nut",
    "dairy": "dairy",
    "milk": "dairy",
    "lactose": "dairy",
    "egg": "egg",
    "eggs": "egg",
    "gluten": "gluten",
    "wheat": "gluten",
    "soy": "soy",
    "soya": "soy",
    "soybean": "soy",
    "soybeans": "soy",
    "shellfish": "shellfish",
    "prawn": "shellfish",
    "prawns": "shellfish",
    "shrimp": "shellfish",
    "shrimps": "shellfish",
    "crab": "shellfish",
    "lobster": "shellfish",
    "sesame": "sesame",
    "sesame_seed": "sesame",
    "sesame_seeds": "sesame",
    "fish": "fish",
}


@dataclass(frozen=True)
class RuleResult:
    ok: bool
    code: str | None = None
    reason: str | None = None


def normalize_diet(diet: str | None) -> str | None:
    """Normalize a diet string to one of jain, veg, eggetarian, nonveg."""
    if not diet:
        return None
    val = diet.strip().lower().replace("-", "").replace("_", "").replace(" ", "")
    aliases = {
        "vegetarian": "veg",
        "veg": "veg",
        "jain": "jain",
        "eggetarian": "eggetarian",
        "egg": "eggetarian",
        "eggeterian": "eggetarian",
        "nonveg": "nonveg",
        "nonvegetarian": "nonveg",
    }
    normalized = aliases.get(val)
    return normalized if normalized in VALID_DIETS else None


def normalize_allergen(name: str) -> str:
    """Normalize an allergen token (e.g. 'Peanuts' -> 'peanut', 'tree-nuts' -> 'tree_nut')."""
    cleaned = re.sub(r"[\s\-]+", "_", name.strip().lower())
    cleaned = re.sub(r"[^a-z0-9_]", "", cleaned)
    if cleaned in _ALLERGEN_ALIASES:
        return _ALLERGEN_ALIASES[cleaned]
    # Fallback: naive singularization for unrecognized plural forms like 'mustards'.
    if cleaned.endswith("s") and len(cleaned) > 3 and not cleaned.endswith("ss"):
        singular = cleaned[:-1]
        if singular in _ALLERGEN_ALIASES:
            return _ALLERGEN_ALIASES[singular]
        return singular
    return cleaned


def normalize_allergens(items: Iterable[str] | None) -> list[str] | None:
    """Normalize a list of allergen names, preserving None as 'unknown'."""
    if items is None:
        return None
    seen: set[str] = set()
    result: list[str] = []
    for raw in items:
        if raw is None:
            continue
        text = str(raw).strip()
        if not text:
            continue
        norm = normalize_allergen(text)
        if norm and norm not in seen:
            seen.add(norm)
            result.append(norm)
    return result


def check_diet(diet: str | None, dish: Mapping[str, object]) -> RuleResult:
    """Enforce diet compatibility against dish veg_type, jain_friendly, and egg allergen."""
    norm_diet = normalize_diet(diet)
    if norm_diet is None:
        return RuleResult(False, "DIET_REQUIRED", "A valid diet (jain, veg, eggetarian, or nonveg) is required.")

    veg_type = str(dish.get("veg_type") or "").strip().lower()
    jain_friendly = bool(dish.get("jain_friendly", False))
    dish_allergens_raw = dish.get("allergens")
    dish_allergens = normalize_allergens(dish_allergens_raw) if isinstance(dish_allergens_raw, (list, tuple, set)) else None

    if norm_diet == "jain":
        if veg_type == "veg" and jain_friendly:
            return RuleResult(True)
        return RuleResult(False, "DIET_VIOLATION", f"{dish.get('name', 'Dish')} is not Jain-friendly.")

    if norm_diet == "veg":
        has_egg_allergen = dish_allergens is not None and "egg" in dish_allergens
        if veg_type == "veg" and not has_egg_allergen:
            return RuleResult(True)
        return RuleResult(
            False,
            "DIET_VIOLATION",
            f"{dish.get('name', 'Dish')} contains non-veg or egg and does not fit a veg diet.",
        )

    if norm_diet == "eggetarian":
        if veg_type in ("veg", "egg"):
            return RuleResult(True)
        return RuleResult(
            False,
            "DIET_VIOLATION",
            f"{dish.get('name', 'Dish')} is non-veg and does not fit an eggetarian diet.",
        )

    # norm_diet == "nonveg"
    return RuleResult(True)


def check_allergens(user_allergens: Sequence[str] | None, dish: Mapping[str, object]) -> RuleResult:
    """Block allergen matches. Fail closed if dish allergen data is missing and user has any allergy."""
    norm_user = normalize_allergens(user_allergens)
    if norm_user is None:
        # Unknown user allergy status is not silently assumed safe.
        return RuleResult(False, "ALLERGIES_UNKNOWN", "Please tell me your food allergies (or confirm none) before ordering.")

    if not norm_user:
        return RuleResult(True)

    dish_raw = dish.get("allergens")
    if dish_raw is None:
        return RuleResult(
            False,
            "ALLERGEN_DATA_MISSING",
            f"Allergen information is missing for {dish.get('name', 'this dish')}, so it is blocked for your safety.",
        )

    norm_dish = normalize_allergens(dish_raw)
    if norm_dish is None:
        return RuleResult(
            False,
            "ALLERGEN_DATA_MISSING",
            f"Allergen information is missing for {dish.get('name', 'this dish')}, so it is blocked for your safety.",
        )

    matches = sorted(set(norm_user).intersection(norm_dish))
    if matches:
        joined = ", ".join(matches)
        return RuleResult(
            False,
            "ALLERGEN_BLOCKED",
            f"{dish.get('name', 'This dish')} contains your blocked allergen(s): {joined}.",
        )

    return RuleResult(True)


def effective_budget(request_budget: int | None, profile_default_budget: int | None) -> int | None:
    """Use the budget stated in this request if present, otherwise fall back to profile default."""
    if request_budget is not None:
        return int(request_budget)
    if profile_default_budget is not None:
        return int(profile_default_budget)
    return None


def compute_cart_total(items: Sequence[Mapping[str, object]]) -> int:
    """Compute cart total in INR. Dataset defines no delivery, tax, or packaging fees."""
    total = 0
    for item in items:
        price = int(item["price"])
        qty = int(item["quantity"])
        if qty < 0 or price < 0:
            raise ValueError("Price and quantity must be non-negative.")
        total += price * qty
    return total


def check_budget(total: int, budget: int | None) -> RuleResult:
    """Ensure cart total does not exceed the effective budget."""
    if budget is None:
        return RuleResult(True)
    if budget < 0:
        return RuleResult(False, "INVALID_BUDGET", "Budget must be non-negative.")
    if total > budget:
        return RuleResult(
            False,
            "BUDGET_EXCEEDED",
            f"Total ₹{total} exceeds your budget of ₹{budget} (by ₹{total - budget}).",
        )
    return RuleResult(True)


def requires_high_value_ack(total: int) -> bool:
    """Totals strictly above ₹2,000 require a second explicit confirmation."""
    return total > HIGH_VALUE_THRESHOLD


def _parse_hhmm(value: str) -> time:
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", value.strip())
    if not match:
        raise ValueError(f"Invalid time format: {value!r}")
    hour, minute = int(match.group(1)), int(match.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Time out of range: {value!r}")
    return time(hour=hour, minute=minute)


def is_within_open_hours(open_hours: str | None, now_ist: datetime | None = None) -> bool:
    """Check whether a given IST time falls within 'HH:MM-HH:MM', including overnight windows."""
    if not open_hours or "-" not in open_hours:
        return False
    parts = open_hours.split("-", 1)
    try:
        start = _parse_hhmm(parts[0])
        end = _parse_hhmm(parts[1])
    except ValueError:
        return False

    if now_ist is None:
        current = datetime.now(IST).time()
    elif now_ist.tzinfo is None:
        current = now_ist.replace(tzinfo=IST).time()
    else:
        current = now_ist.astimezone(IST).time()

    # Compare hour/minute/second without timezone attachment.
    cur = time(current.hour, current.minute, current.second)
    if start == end:
        return True  # 24-hour window
    if start < end:
        return start <= cur < end
    # Overnight window crossing midnight (e.g. 18:00-02:00).
    return cur >= start or cur < end


def check_restaurant_open(restaurant: Mapping[str, object], now_ist: datetime | None = None) -> RuleResult:
    """Require both is_open=True and current Asia/Kolkata time within open_hours."""
    name = restaurant.get("name", "Restaurant")
    if not bool(restaurant.get("is_open", False)):
        return RuleResult(False, "RESTAURANT_CLOSED", f"{name} is currently closed.")
    open_hours = str(restaurant.get("open_hours") or "")
    if not is_within_open_hours(open_hours, now_ist=now_ist):
        return RuleResult(
            False,
            "OUTSIDE_OPEN_HOURS",
            f"{name} is outside its open hours ({open_hours} IST).",
        )
    return RuleResult(True)


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance in kilometers between two latitude/longitude points."""
    earth_radius_km = 6371.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return earth_radius_km * c


def estimate_eta_minutes(
    prep_minutes: int,
    rest_lat: float,
    rest_lng: float,
    user_lat: float,
    user_lng: float,
    minutes_per_km: float = MINUTES_PER_KM,
) -> int:
    """ETA = prep_minutes + ceil(haversine_km * MINUTES_PER_KM)."""
    distance_km = haversine_km(rest_lat, rest_lng, user_lat, user_lng)
    return int(math.ceil(max(0, prep_minutes) + distance_km * minutes_per_km))


def compute_order_status(placed_at: datetime, cancelled_at: datetime | None = None, now: datetime | None = None) -> str:
    """Compute order status from elapsed time since placement, unless cancelled."""
    if cancelled_at is not None:
        return "CANCELLED"
    if placed_at.tzinfo is None:
        placed_utc = placed_at.replace(tzinfo=timezone.utc)
    else:
        placed_utc = placed_at.astimezone(timezone.utc)
    if now is None:
        now_utc = datetime.now(timezone.utc)
    elif now.tzinfo is None:
        now_utc = now.replace(tzinfo=timezone.utc)
    else:
        now_utc = now.astimezone(timezone.utc)

    elapsed = max(0.0, (now_utc - placed_utc).total_seconds())
    for threshold, stage in STAGE_THRESHOLDS_SECONDS:
        if elapsed >= threshold:
            return stage
    return "PLACED"


def can_cancel_order(status: str) -> bool:
    """Allow cancelling only while PLACED or ACCEPTED."""
    return status in CANCELLABLE_STATUSES
