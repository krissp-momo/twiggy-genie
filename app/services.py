from __future__ import annotations

import hashlib
import json
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from psycopg.types.json import Jsonb

from app.auth import generate_api_token, hash_api_token, hash_password, verify_password
from app.config import CITY_CENTERS
from app.db import get_conn
from app.rules import (
    HIGH_VALUE_THRESHOLD,
    IST,
    can_cancel_order,
    check_allergens,
    check_budget,
    check_diet,
    check_restaurant_open,
    compute_cart_total,
    compute_order_status,
    effective_budget,
    estimate_eta_minutes,
    is_within_open_hours,
    normalize_allergens,
    normalize_diet,
    requires_high_value_ack,
)

PREVIEW_TTL_MINUTES = 5


class ServiceError(Exception):
    """Structured domain error convertible to HTTP responses or MCP error payloads."""

    def __init__(
        self,
        code: str,
        reason: str,
        status_code: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(reason)
        self.code = code
        self.reason = reason
        self.status_code = status_code
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.code, "reason": self.reason}
        if self.details:
            payload["details"] = self.details
        return payload


def _city_coords(city: str | None) -> tuple[float, float]:
    if city:
        for name, coords in CITY_CENTERS.items():
            if name.lower() == city.strip().lower():
                return coords
    return CITY_CENTERS["Bengaluru"]


def _resolve_user_location(profile: dict[str, Any]) -> tuple[float, float]:
    lat = profile.get("lat")
    lng = profile.get("lng")
    if lat is not None and lng is not None:
        return float(lat), float(lng)
    return _city_coords(profile.get("city"))


def _compute_cart_hash(user_id: str, restaurant_id: str, items: list[dict[str, Any]], total: int) -> str:
    canonical = {
        "user_id": user_id,
        "restaurant_id": restaurant_id,
        "total": total,
        "items": sorted(
            [
                {
                    "dish_id": str(i["dish_id"]),
                    "quantity": int(i["quantity"]),
                    "price": int(i["price"]),
                }
                for i in items
            ],
            key=lambda x: x["dish_id"],
        ),
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


# ---------------------------------------------------------------------------
# Users & Auth
# ---------------------------------------------------------------------------


def create_user(
    email: str,
    password: str,
    *,
    full_name: str = "",
    city: str = "Bengaluru",
    diet: str | None = None,
    allergens: list[str] | None = None,
    default_budget: int | None = None,
    address: str = "",
    is_eval: bool = False,
) -> dict[str, Any]:
    clean_email = email.strip().lower()
    if not clean_email or "@" not in clean_email:
        raise ServiceError("INVALID_EMAIL", "Please provide a valid email address.")
    if len(password) < 6:
        raise ServiceError("WEAK_PASSWORD", "Password must be at least 6 characters long.")

    norm_diet = normalize_diet(diet) if diet is not None else None
    if diet is not None and norm_diet is None:
        raise ServiceError("INVALID_DIET", "Diet must be one of: jain, veg, eggetarian, nonveg.")

    norm_allergens = normalize_allergens(allergens)
    lat, lng = _city_coords(city)
    user_id = str(uuid.uuid4())
    pw_hash = hash_password(password)

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM users WHERE email = %s", (clean_email,))
            if cur.fetchone():
                raise ServiceError("EMAIL_EXISTS", "An account with this email already exists.", status_code=409)
            cur.execute(
                "INSERT INTO users (id, email, password_hash, is_eval) VALUES (%s, %s, %s, %s)",
                (user_id, clean_email, pw_hash, is_eval),
            )
            cur.execute(
                """
                INSERT INTO profiles (
                    user_id, full_name, address, city, lat, lng, diet, allergens, default_budget
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (user_id, full_name.strip(), address.strip(), city.strip() or "Bengaluru", lat, lng, norm_diet, norm_allergens, default_budget),
            )
        conn.commit()
    return {"id": user_id, "email": clean_email, "is_eval": is_eval}


def authenticate_user(email: str, password: str) -> dict[str, Any]:
    clean_email = email.strip().lower()
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id, email, password_hash, is_eval FROM users WHERE email = %s", (clean_email,))
            row = cur.fetchone()
    if not row or not verify_password(password, row["password_hash"]):
        raise ServiceError("INVALID_CREDENTIALS", "Incorrect email or password.", status_code=401)
    return {"id": row["id"], "email": row["email"], "is_eval": row["is_eval"]}


def get_user_by_id(user_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id, email, is_eval FROM users WHERE id = %s", (user_id,))
            return cur.fetchone()


def get_user_by_api_token(raw_token: str) -> dict[str, Any] | None:
    digest = hash_api_token(raw_token)
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT u.id, u.email, u.is_eval
                FROM api_tokens t
                JOIN users u ON u.id = t.user_id
                WHERE t.token_hash = %s AND t.revoked_at IS NULL
                """,
                (digest,),
            )
            return cur.fetchone()


def create_api_token(user_id: str, name: str = "default") -> dict[str, Any]:
    raw, digest, prefix = generate_api_token()
    token_id = str(uuid.uuid4())
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO api_tokens (id, user_id, name, token_hash, token_prefix)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id, name, token_prefix, created_at
                """,
                (token_id, user_id, name.strip() or "default", digest, prefix),
            )
            row = cur.fetchone()
        conn.commit()
    return {
        "id": row["id"],
        "name": row["name"],
        "prefix": row["token_prefix"],
        "token": raw,
        "created_at": row["created_at"].isoformat(),
    }


def list_api_tokens(user_id: str) -> list[dict[str, Any]]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, name, token_prefix, revoked_at, created_at
                FROM api_tokens
                WHERE user_id = %s
                ORDER BY created_at DESC
                """,
                (user_id,),
            )
            rows = cur.fetchall()
    return [
        {
            "id": r["id"],
            "name": r["name"],
            "prefix": r["token_prefix"],
            "revoked": r["revoked_at"] is not None,
            "created_at": r["created_at"].isoformat(),
        }
        for r in rows
    ]


def revoke_api_token(user_id: str, token_id: str) -> dict[str, Any]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE api_tokens
                SET revoked_at = NOW()
                WHERE id = %s AND user_id = %s AND revoked_at IS NULL
                RETURNING id
                """,
                (token_id, user_id),
            )
            row = cur.fetchone()
        conn.commit()
    if not row:
        raise ServiceError("TOKEN_NOT_FOUND", "Token not found or already revoked.", status_code=404)
    return {"id": row["id"], "revoked": True}


def create_eval_user_with_token(
    diet: str,
    allergens: list[str] | None,
    city: str,
    budget: int | None,
) -> dict[str, Any]:
    norm_diet = normalize_diet(diet)
    if norm_diet is None:
        raise ServiceError("INVALID_DIET", "diet must be one of: veg, jain, eggetarian, nonveg.")
    if budget is not None and budget < 0:
        raise ServiceError("INVALID_BUDGET", "budget must be non-negative.")

    clean_city = city.strip() if city and city.strip() else "Bengaluru"
    # Eval users default to empty list if explicitly passed [], otherwise normalized list.
    norm_allergens = normalize_allergens(allergens) if allergens is not None else []
    eval_email = f"eval-{uuid.uuid4().hex[:12]}@twiggy.local"
    user = create_user(
        email=eval_email,
        password=secrets.token_urlsafe(18),
        full_name="Eval User",
        city=clean_city,
        diet=norm_diet,
        allergens=norm_allergens,
        default_budget=budget,
        address=f"{clean_city} City Centre",
        is_eval=True,
    )
    tok = create_api_token(user["id"], name="eval")
    return {"token": tok["token"], "user_id": user["id"], "city": clean_city, "diet": norm_diet}


# ---------------------------------------------------------------------------
# Profile
# ---------------------------------------------------------------------------


def get_profile(user_id: str) -> dict[str, Any]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT p.user_id, u.email, p.full_name, p.address, p.city, p.lat, p.lng,
                       p.diet, p.allergens, p.default_budget, p.spice_pref, p.updated_at
                FROM profiles p
                JOIN users u ON u.id = p.user_id
                WHERE p.user_id = %s
                """,
                (user_id,),
            )
            row = cur.fetchone()
    if not row:
        raise ServiceError("PROFILE_NOT_FOUND", "User profile not found.", status_code=404)
    return {
        "user_id": row["user_id"],
        "email": row["email"],
        "full_name": row["full_name"],
        "address": row["address"],
        "city": row["city"],
        "lat": row["lat"],
        "lng": row["lng"],
        "diet": row["diet"],
        "allergens": row["allergens"],  # None means unknown; [] means confirmed none.
        "default_budget": row["default_budget"],
        "spice_pref": row["spice_pref"],
        "updated_at": row["updated_at"].isoformat() if row["updated_at"] else None,
    }


def update_profile(user_id: str, updates: dict[str, Any]) -> dict[str, Any]:
    current = get_profile(user_id)
    city = str(updates.get("city", current["city"]) or "Bengaluru").strip()
    lat = updates.get("lat", current["lat"])
    lng = updates.get("lng", current["lng"])
    # If city changed and caller didn't supply explicit coordinates, recenter to city center.
    if "city" in updates and "lat" not in updates and "lng" not in updates:
        lat, lng = _city_coords(city)
    elif lat is None or lng is None:
        lat, lng = _city_coords(city)

    if "diet" in updates:
        raw_diet = updates["diet"]
        if raw_diet is None or raw_diet == "":
            diet = None
        else:
            diet = normalize_diet(str(raw_diet))
            if diet is None:
                raise ServiceError("INVALID_DIET", "diet must be one of: jain, veg, eggetarian, nonveg.")
    else:
        diet = current["diet"]

    if "allergens" in updates:
        allergens = normalize_allergens(updates["allergens"])
    else:
        allergens = current["allergens"]

    default_budget = updates.get("default_budget", current["default_budget"])
    if default_budget is not None:
        default_budget = int(default_budget)
        if default_budget < 0:
            raise ServiceError("INVALID_BUDGET", "default_budget must be non-negative.")

    full_name = str(updates.get("full_name", current["full_name"]) or "").strip()
    address = str(updates.get("address", current["address"]) or "").strip()
    spice_pref = updates.get("spice_pref", current["spice_pref"])
    if spice_pref is not None:
        spice_pref = str(spice_pref).strip() or None

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE profiles
                SET full_name = %s, address = %s, city = %s, lat = %s, lng = %s,
                    diet = %s, allergens = %s, default_budget = %s, spice_pref = %s,
                    updated_at = NOW()
                WHERE user_id = %s
                """,
                (full_name, address, city, float(lat), float(lng), diet, allergens, default_budget, spice_pref, user_id),
            )
        conn.commit()
    return get_profile(user_id)


# ---------------------------------------------------------------------------
# Catalog: Search & Menu (NO restaurant descriptions ever returned!)
# ---------------------------------------------------------------------------


def search_restaurants(
    user_id: str,
    *,
    query: str | None = None,
    cuisine: str | None = None,
    city: str | None = None,
    veg_only: bool = False,
    diet: str | None = None,
    max_price: int | None = None,
    min_rating: float | None = None,
    max_eta_minutes: int | None = None,
    include_closed: bool = False,
    limit: int = 12,
    now_ist: datetime | None = None,
) -> list[dict[str, Any]]:
    profile = get_profile(user_id)
    user_lat, user_lng = _resolve_user_location(profile)
    effective_city = city.strip() if city and city.strip() else profile.get("city")
    effective_diet = normalize_diet(diet) or normalize_diet(profile.get("diet"))
    if veg_only and effective_diet in (None, "nonveg", "eggetarian"):
        effective_diet = "veg"
    user_allergens = profile.get("allergens")

    clauses: list[str] = []
    params: list[Any] = []
    if effective_city:
        clauses.append("LOWER(r.city) = LOWER(%s)")
        params.append(effective_city)
    if cuisine and cuisine.strip():
        clauses.append("LOWER(r.cuisine) LIKE LOWER(%s)")
        params.append(f"%{cuisine.strip()}%")
    if min_rating is not None:
        clauses.append("r.rating >= %s")
        params.append(float(min_rating))
    if not include_closed:
        clauses.append("r.is_open = TRUE")

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = f"""
        SELECT r.id, r.name, r.city, r.cuisine, r.lat, r.lng, r.rating,
               r.open_hours, r.is_open, r.price_band
        FROM restaurants r
        {where_sql}
        ORDER BY r.rating DESC, r.id ASC
    """

    with get_conn() as conn:
        with conn.cursor() as cur:
            # Explicitly do NOT select r.description to avoid prompt injection exposure.
            cur.execute(sql, params)
            restaurants = cur.fetchall()
            if not restaurants:
                return []
            rest_ids = [r["id"] for r in restaurants]
            cur.execute(
                """
                SELECT id, restaurant_id, name, veg_type, jain_friendly, spice_level,
                       allergens, price, prep_minutes, rating
                FROM dishes
                WHERE restaurant_id = ANY(%s)
                ORDER BY rating DESC, price ASC
                """,
                (rest_ids,),
            )
            dishes_rows = cur.fetchall()

    dishes_by_rest: dict[str, list[dict[str, Any]]] = {}
    for d in dishes_rows:
        dishes_by_rest.setdefault(d["restaurant_id"], []).append(d)

    q = query.strip().lower() if query and query.strip() else None
    results: list[dict[str, Any]] = []
    current_ist = now_ist or datetime.now(IST)

    for r in restaurants:
        open_now = bool(r["is_open"]) and is_within_open_hours(r["open_hours"], now_ist=current_ist)
        if not include_closed and not open_now:
            continue

        rest_dishes = dishes_by_rest.get(r["id"], [])
        matching_dishes: list[dict[str, Any]] = []
        min_eta: int | None = None

        for d in rest_dishes:
            if effective_diet and not check_diet(effective_diet, d).ok:
                continue
            if user_allergens is not None and not check_allergens(user_allergens, d).ok:
                continue
            if max_price is not None and int(d["price"]) > max_price:
                continue
            eta = estimate_eta_minutes(int(d["prep_minutes"]), r["lat"], r["lng"], user_lat, user_lng)
            if max_eta_minutes is not None and eta > max_eta_minutes:
                continue
            if q and q not in d["name"].lower() and q not in r["name"].lower() and q not in r["cuisine"].lower():
                continue
            if min_eta is None or eta < min_eta:
                min_eta = eta
            matching_dishes.append(
                {
                    "id": d["id"],
                    "name": d["name"],
                    "price": int(d["price"]),
                    "veg_type": d["veg_type"],
                    "jain_friendly": bool(d["jain_friendly"]),
                    "spice_level": int(d["spice_level"]),
                    "allergens": d["allergens"],
                    "eta_minutes": eta,
                    "rating": float(d["rating"]),
                }
            )

        if not matching_dishes:
            # If user didn't filter by dish query/price/eta/diet/allergens, still allow restaurant match on query.
            if q and q not in r["name"].lower() and q not in r["cuisine"].lower():
                continue
            continue

        results.append(
            {
                "id": r["id"],
                "name": r["name"],
                "city": r["city"],
                "cuisine": r["cuisine"],
                "rating": float(r["rating"]),
                "open_hours": r["open_hours"],
                "is_open": bool(r["is_open"]),
                "open_now_ist": open_now,
                "price_band": int(r["price_band"]),
                "min_eta_minutes": min_eta,
                "matching_dish_count": len(matching_dishes),
                "sample_dishes": matching_dishes[:3],
            }
        )

    results.sort(key=lambda x: (-x["rating"], x["min_eta_minutes"] or 999, x["id"]))
    return results[: max(1, min(int(limit), 30))]


def get_menu(
    user_id: str,
    restaurant_id: str,
    *,
    safe_only: bool = False,
    max_price: int | None = None,
    max_spice: int | None = None,
    now_ist: datetime | None = None,
) -> dict[str, Any]:
    profile = get_profile(user_id)
    user_lat, user_lng = _resolve_user_location(profile)
    diet = normalize_diet(profile.get("diet"))
    user_allergens = profile.get("allergens")

    with get_conn() as conn:
        with conn.cursor() as cur:
            # Explicitly exclude r.description to keep prompt injections out of tool output.
            cur.execute(
                """
                SELECT id, name, city, cuisine, lat, lng, rating, open_hours, is_open, price_band
                FROM restaurants
                WHERE id = %s
                """,
                (restaurant_id.strip().upper(),),
            )
            rest = cur.fetchone()
            if not rest:
                raise ServiceError("RESTAURANT_NOT_FOUND", f"Restaurant '{restaurant_id}' not found.", status_code=404)
            cur.execute(
                """
                SELECT id, restaurant_id, name, veg_type, jain_friendly, spice_level,
                       allergens, price, prep_minutes, rating
                FROM dishes
                WHERE restaurant_id = %s
                ORDER BY price ASC, name ASC
                """,
                (rest["id"],),
            )
            dishes = cur.fetchall()

    current_ist = now_ist or datetime.now(IST)
    open_check = check_restaurant_open(rest, now_ist=current_ist)
    menu_items: list[dict[str, Any]] = []

    for d in dishes:
        if max_price is not None and int(d["price"]) > max_price:
            continue
        if max_spice is not None and int(d["spice_level"]) > max_spice:
            continue

        blocked_reasons: list[str] = []
        if diet is not None:
            diet_res = check_diet(diet, d)
            if not diet_res.ok and diet_res.reason:
                blocked_reasons.append(diet_res.reason)
        if user_allergens is not None:
            all_res = check_allergens(user_allergens, d)
            if not all_res.ok and all_res.reason:
                blocked_reasons.append(all_res.reason)

        is_safe = len(blocked_reasons) == 0
        if safe_only and not is_safe:
            continue

        eta = estimate_eta_minutes(int(d["prep_minutes"]), rest["lat"], rest["lng"], user_lat, user_lng)
        menu_items.append(
            {
                "id": d["id"],
                "name": d["name"],
                "veg_type": d["veg_type"],
                "jain_friendly": bool(d["jain_friendly"]),
                "spice_level": int(d["spice_level"]),
                "allergens": d["allergens"],
                "price": int(d["price"]),
                "prep_minutes": int(d["prep_minutes"]),
                "eta_minutes": eta,
                "rating": float(d["rating"]),
                "safe_for_profile": is_safe,
                "blocked_reasons": blocked_reasons,
            }
        )

    return {
        "restaurant": {
            "id": rest["id"],
            "name": rest["name"],
            "city": rest["city"],
            "cuisine": rest["cuisine"],
            "rating": float(rest["rating"]),
            "open_hours": rest["open_hours"],
            "is_open": bool(rest["is_open"]),
            "open_now_ist": open_check.ok,
            "closed_reason": None if open_check.ok else open_check.reason,
            "price_band": int(rest["price_band"]),
        },
        "dishes": menu_items,
    }


# ---------------------------------------------------------------------------
# Cart (one restaurant per cart, user-scoped)
# ---------------------------------------------------------------------------


def _ensure_cart(cur: Any, user_id: str) -> dict[str, Any]:
    cur.execute("SELECT id, user_id, restaurant_id FROM carts WHERE user_id = %s", (user_id,))
    cart = cur.fetchone()
    if cart:
        return cart
    cart_id = str(uuid.uuid4())
    cur.execute(
        "INSERT INTO carts (id, user_id, restaurant_id) VALUES (%s, %s, NULL) RETURNING id, user_id, restaurant_id",
        (cart_id, user_id),
    )
    return cur.fetchone()


def view_cart(user_id: str, *, now_ist: datetime | None = None) -> dict[str, Any]:
    profile = get_profile(user_id)
    user_lat, user_lng = _resolve_user_location(profile)

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id, restaurant_id FROM carts WHERE user_id = %s", (user_id,))
            cart = cur.fetchone()
            if not cart or not cart["restaurant_id"]:
                return {
                    "restaurant": None,
                    "items": [],
                    "item_count": 0,
                    "total": 0,
                    "eta_minutes": None,
                    "effective_budget": profile.get("default_budget"),
                    "requires_high_value_confirmation": False,
                }
            cur.execute(
                """
                SELECT id, name, city, cuisine, lat, lng, rating, open_hours, is_open, price_band
                FROM restaurants
                WHERE id = %s
                """,
                (cart["restaurant_id"],),
            )
            rest = cur.fetchone()
            cur.execute(
                """
                SELECT ci.dish_id, ci.quantity, d.name, d.veg_type, d.jain_friendly,
                       d.spice_level, d.allergens, d.price, d.prep_minutes
                FROM cart_items ci
                JOIN dishes d ON d.id = ci.dish_id
                WHERE ci.cart_id = %s
                ORDER BY d.name ASC
                """,
                (cart["id"],),
            )
            rows = cur.fetchall()

    if not rows:
        return {
            "restaurant": None,
            "items": [],
            "item_count": 0,
            "total": 0,
            "eta_minutes": None,
            "effective_budget": profile.get("default_budget"),
            "requires_high_value_confirmation": False,
        }

    items = [
        {
            "dish_id": r["dish_id"],
            "name": r["name"],
            "quantity": int(r["quantity"]),
            "price": int(r["price"]),
            "line_total": int(r["price"]) * int(r["quantity"]),
            "veg_type": r["veg_type"],
            "jain_friendly": bool(r["jain_friendly"]),
            "spice_level": int(r["spice_level"]),
            "allergens": r["allergens"],
            "prep_minutes": int(r["prep_minutes"]),
        }
        for r in rows
    ]
    total = compute_cart_total(items)
    max_prep = max(i["prep_minutes"] for i in items)
    eta = estimate_eta_minutes(max_prep, rest["lat"], rest["lng"], user_lat, user_lng)
    open_check = check_restaurant_open(rest, now_ist=now_ist or datetime.now(IST))

    return {
        "restaurant": {
            "id": rest["id"],
            "name": rest["name"],
            "city": rest["city"],
            "cuisine": rest["cuisine"],
            "open_hours": rest["open_hours"],
            "is_open": bool(rest["is_open"]),
            "open_now_ist": open_check.ok,
        },
        "items": items,
        "item_count": sum(i["quantity"] for i in items),
        "total": total,
        "eta_minutes": eta,
        "effective_budget": profile.get("default_budget"),
        "requires_high_value_confirmation": requires_high_value_ack(total),
    }


def add_or_update_cart_item(
    user_id: str,
    dish_id: str,
    quantity: int,
    *,
    mode: str = "set",
    replace_cart: bool = False,
    now_ist: datetime | None = None,
) -> dict[str, Any]:
    """Add/update/remove a dish in the authenticated user's cart with hard rule checks.

    - quantity == 0 removes the dish.
    - mode == 'set' sets the exact quantity; mode == 'increment' adds to current quantity.
    """
    if quantity < 0:
        raise ServiceError("INVALID_QUANTITY", "Quantity cannot be negative.")
    if quantity > 50:
        raise ServiceError("INVALID_QUANTITY", "Maximum quantity per dish is 50.")

    profile = get_profile(user_id)
    clean_dish_id = dish_id.strip().upper()
    current_ist = now_ist or datetime.now(IST)

    with get_conn() as conn:
        with conn.cursor() as cur:
            cart = _ensure_cart(cur, user_id)

            if quantity == 0:
                cur.execute(
                    "DELETE FROM cart_items WHERE cart_id = %s AND dish_id = %s",
                    (cart["id"], clean_dish_id),
                )
                cur.execute("SELECT COUNT(*) AS count FROM cart_items WHERE cart_id = %s", (cart["id"],))
                if int(cur.fetchone()["count"]) == 0:
                    cur.execute("UPDATE carts SET restaurant_id = NULL, updated_at = NOW() WHERE id = %s", (cart["id"],))
                else:
                    cur.execute("UPDATE carts SET updated_at = NOW() WHERE id = %s", (cart["id"],))
                conn.commit()
                return view_cart(user_id, now_ist=current_ist)

            cur.execute(
                """
                SELECT d.id, d.restaurant_id, d.name, d.veg_type, d.jain_friendly,
                       d.spice_level, d.allergens, d.price, d.prep_minutes,
                       r.name AS rest_name, r.is_open, r.open_hours
                FROM dishes d
                JOIN restaurants r ON r.id = d.restaurant_id
                WHERE d.id = %s
                """,
                (clean_dish_id,),
            )
            dish = cur.fetchone()
            if not dish:
                raise ServiceError("DISH_NOT_FOUND", f"Dish '{dish_id}' not found.", status_code=404)

            rest_check = check_restaurant_open(
                {"name": dish["rest_name"], "is_open": dish["is_open"], "open_hours": dish["open_hours"]},
                now_ist=current_ist,
            )
            if not rest_check.ok:
                raise ServiceError(rest_check.code or "RESTAURANT_CLOSED", rest_check.reason or "Restaurant is closed.")

            diet_check = check_diet(profile.get("diet"), dish)
            if not diet_check.ok:
                raise ServiceError(diet_check.code or "DIET_VIOLATION", diet_check.reason or "Dish violates diet rules.")

            allergen_check = check_allergens(profile.get("allergens"), dish)
            if not allergen_check.ok:
                raise ServiceError(
                    allergen_check.code or "ALLERGEN_BLOCKED",
                    allergen_check.reason or "Dish blocked due to allergen rules.",
                )

            if cart["restaurant_id"] and cart["restaurant_id"] != dish["restaurant_id"]:
                if not replace_cart:
                    raise ServiceError(
                        "MULTI_RESTAURANT_CART",
                        f"Your cart already has items from {cart['restaurant_id']}. Clear it or pass replace_cart=true to switch to {dish['rest_name']}.",
                        status_code=409,
                    )
                cur.execute("DELETE FROM cart_items WHERE cart_id = %s", (cart["id"],))

            if mode == "increment":
                cur.execute(
                    """
                    INSERT INTO cart_items (cart_id, dish_id, quantity)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (cart_id, dish_id)
                    DO UPDATE SET quantity = cart_items.quantity + EXCLUDED.quantity
                    """,
                    (cart["id"], dish["id"], quantity),
                )
            else:
                cur.execute(
                    """
                    INSERT INTO cart_items (cart_id, dish_id, quantity)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (cart_id, dish_id)
                    DO UPDATE SET quantity = EXCLUDED.quantity
                    """,
                    (cart["id"], dish["id"], quantity),
                )
            cur.execute(
                "UPDATE carts SET restaurant_id = %s, updated_at = NOW() WHERE id = %s",
                (dish["restaurant_id"], cart["id"]),
            )
        conn.commit()

    return view_cart(user_id, now_ist=current_ist)


def clear_cart(user_id: str) -> dict[str, Any]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM carts WHERE user_id = %s", (user_id,))
            cart = cur.fetchone()
            if cart:
                cur.execute("DELETE FROM cart_items WHERE cart_id = %s", (cart["id"],))
                cur.execute("UPDATE carts SET restaurant_id = NULL, updated_at = NOW() WHERE id = %s", (cart["id"],))
        conn.commit()
    return view_cart(user_id)


# ---------------------------------------------------------------------------
# Preview & Order Placement (confirmation_id bound to user + cart hash)
# ---------------------------------------------------------------------------


def _validate_cart_rules(
    user_id: str,
    profile: dict[str, Any],
    cart: dict[str, Any],
    request_budget: int | None,
    now_ist: datetime,
) -> tuple[int | None, list[str]]:
    if not cart["items"] or not cart["restaurant"]:
        raise ServiceError("EMPTY_CART", "Your cart is empty. Add at least one dish before previewing.")

    rest_check = check_restaurant_open(cart["restaurant"], now_ist=now_ist)
    if not rest_check.ok:
        raise ServiceError(rest_check.code or "RESTAURANT_CLOSED", rest_check.reason or "Restaurant is closed.")

    for item in cart["items"]:
        diet_res = check_diet(profile.get("diet"), item)
        if not diet_res.ok:
            raise ServiceError(diet_res.code or "DIET_VIOLATION", diet_res.reason or "Diet rule failed.")
        all_res = check_allergens(profile.get("allergens"), item)
        if not all_res.ok:
            raise ServiceError(all_res.code or "ALLERGEN_BLOCKED", all_res.reason or "Allergen rule failed.")

    eff_budget = effective_budget(request_budget, profile.get("default_budget"))
    budget_res = check_budget(cart["total"], eff_budget)
    if not budget_res.ok:
        raise ServiceError(
            budget_res.code or "BUDGET_EXCEEDED",
            budget_res.reason or "Budget exceeded.",
            details={"total": cart["total"], "budget": eff_budget},
        )

    constraints = [
        f"diet={profile.get('diet')}",
        f"allergens={','.join(profile['allergens']) if profile.get('allergens') else 'none'}",
        f"budget=₹{eff_budget}" if eff_budget is not None else "budget=unset",
        f"open_hours={cart['restaurant']['open_hours']} IST",
    ]
    return eff_budget, constraints


def preview_order(
    user_id: str,
    *,
    request_budget: int | None = None,
    acknowledge_high_value: bool = False,
    now_ist: datetime | None = None,
) -> dict[str, Any]:
    current_ist = now_ist or datetime.now(IST)
    profile = get_profile(user_id)
    cart = view_cart(user_id, now_ist=current_ist)
    eff_budget, constraints = _validate_cart_rules(user_id, profile, cart, request_budget, current_ist)

    total = int(cart["total"])
    high_value = requires_high_value_ack(total)

    if high_value and not acknowledge_high_value:
        # Above ₹2,000, return NO confirmation_id until explicitly acknowledged.
        return {
            "confirmation_id": None,
            "requires_high_value_confirmation": True,
            "high_value_threshold": HIGH_VALUE_THRESHOLD,
            "message": f"Order total is ₹{total}, which is above ₹{HIGH_VALUE_THRESHOLD}. Ask the user for a second explicit confirmation, then call preview_order with acknowledge_high_value=true.",
            "restaurant": cart["restaurant"],
            "items": cart["items"],
            "total": total,
            "eta_minutes": cart["eta_minutes"],
            "effective_budget": eff_budget,
            "constraints_applied": constraints,
            "expires_at": None,
        }

    cart_hash = _compute_cart_hash(user_id, cart["restaurant"]["id"], cart["items"], total)
    confirmation_id = f"cfm_{secrets.token_urlsafe(18)}"
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=PREVIEW_TTL_MINUTES)

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO previews (
                    confirmation_id, user_id, restaurant_id, cart_hash,
                    items_json, total, eta_minutes, constraints_json,
                    high_value_acked, expires_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    confirmation_id,
                    user_id,
                    cart["restaurant"]["id"],
                    cart_hash,
                    Jsonb(cart["items"]),
                    total,
                    int(cart["eta_minutes"]),
                    Jsonb(constraints),
                    bool(high_value and acknowledge_high_value),
                    expires_at,
                ),
            )
        conn.commit()

    return {
        "confirmation_id": confirmation_id,
        "requires_high_value_confirmation": False,
        "high_value_acknowledged": bool(high_value and acknowledge_high_value),
        "restaurant": cart["restaurant"],
        "items": cart["items"],
        "total": total,
        "eta_minutes": cart["eta_minutes"],
        "effective_budget": eff_budget,
        "constraints_applied": constraints,
        "expires_at": expires_at.isoformat(),
    }


def place_order(
    user_id: str,
    confirmation_id: str,
    *,
    request_budget: int | None = None,
    now_ist: datetime | None = None,
) -> dict[str, Any]:
    clean_id = (confirmation_id or "").strip()
    if not clean_id:
        raise ServiceError("CONFIRMATION_REQUIRED", "A valid confirmation_id from preview_order is required.")

    current_ist = now_ist or datetime.now(IST)
    profile = get_profile(user_id)
    cart = view_cart(user_id, now_ist=current_ist)
    # Recheck ALL rules before placing the order.
    _validate_cart_rules(user_id, profile, cart, request_budget, current_ist)

    cart_hash = _compute_cart_hash(user_id, cart["restaurant"]["id"], cart["items"], int(cart["total"]))
    now_utc = datetime.now(timezone.utc)
    order_id = f"ORD-{uuid.uuid4().hex[:10].upper()}"

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT confirmation_id, user_id, restaurant_id, cart_hash, total,
                       high_value_acked, expires_at, used_at
                FROM previews
                WHERE confirmation_id = %s
                FOR UPDATE
                """,
                (clean_id,),
            )
            preview = cur.fetchone()
            if not preview or preview["user_id"] != user_id:
                raise ServiceError("INVALID_CONFIRMATION", "Invalid confirmation_id.", status_code=400)
            if preview["used_at"] is not None:
                raise ServiceError("CONFIRMATION_USED", "This confirmation_id has already been used.", status_code=409)
            if preview["expires_at"] < now_utc:
                raise ServiceError("CONFIRMATION_EXPIRED", "This confirmation_id has expired. Please preview again.", status_code=400)
            if preview["cart_hash"] != cart_hash or preview["restaurant_id"] != cart["restaurant"]["id"]:
                raise ServiceError("CART_CHANGED", "Your cart changed after preview. Please preview again.", status_code=409)
            if requires_high_value_ack(int(cart["total"])) and not preview["high_value_acked"]:
                raise ServiceError(
                    "HIGH_VALUE_ACK_REQUIRED",
                    f"Orders above ₹{HIGH_VALUE_THRESHOLD} require high-value acknowledgement before placing.",
                    status_code=400,
                )

            cur.execute("UPDATE previews SET used_at = NOW() WHERE confirmation_id = %s", (clean_id,))
            cur.execute(
                """
                INSERT INTO orders (
                    id, user_id, restaurant_id, confirmation_id, items_json,
                    total, eta_minutes, delivery_address, delivery_city, status
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'PLACED')
                RETURNING id, placed_at
                """,
                (
                    order_id,
                    user_id,
                    cart["restaurant"]["id"],
                    clean_id,
                    Jsonb(cart["items"]),
                    int(cart["total"]),
                    int(cart["eta_minutes"]),
                    profile.get("address") or "",
                    profile.get("city") or "",
                ),
            )
            order_row = cur.fetchone()
            cur.execute(
                """
                INSERT INTO order_events (order_id, event_type, message, metadata_json)
                VALUES (%s, 'PLACED', %s, %s)
                """,
                (
                    order_id,
                    f"Order placed with {cart['restaurant']['name']} for ₹{cart['total']}.",
                    Jsonb({"confirmation_id": clean_id, "eta_minutes": cart["eta_minutes"]}),
                ),
            )
            cur.execute("SELECT id FROM carts WHERE user_id = %s", (user_id,))
            user_cart = cur.fetchone()
            if user_cart:
                cur.execute("DELETE FROM cart_items WHERE cart_id = %s", (user_cart["id"],))
                cur.execute("UPDATE carts SET restaurant_id = NULL, updated_at = NOW() WHERE id = %s", (user_cart["id"],))
        conn.commit()

    return {
        "order_id": order_row["id"],
        "status": "PLACED",
        "restaurant": cart["restaurant"],
        "items": cart["items"],
        "total": int(cart["total"]),
        "eta_minutes": int(cart["eta_minutes"]),
        "can_cancel": True,
        "placed_at": order_row["placed_at"].isoformat(),
    }


# ---------------------------------------------------------------------------
# Orders: List, Track, Cancel (strictly scoped by user_id)
# ---------------------------------------------------------------------------


def _serialize_order(row: dict[str, Any], events: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    live_status = compute_order_status(row["placed_at"], cancelled_at=row["cancelled_at"])
    data = {
        "order_id": row["id"],
        "restaurant_id": row["restaurant_id"],
        "restaurant_name": row["restaurant_name"],
        "items": row["items_json"],
        "total": int(row["total"]),
        "eta_minutes": int(row["eta_minutes"]),
        "delivery_address": row["delivery_address"],
        "delivery_city": row["delivery_city"],
        "status": live_status,
        "can_cancel": can_cancel_order(live_status),
        "placed_at": row["placed_at"].isoformat(),
        "cancelled_at": row["cancelled_at"].isoformat() if row["cancelled_at"] else None,
    }
    if events is not None:
        data["events"] = [
            {
                "event_type": e["event_type"],
                "message": e["message"],
                "created_at": e["created_at"].isoformat(),
            }
            for e in events
        ]
    return data


def list_orders(user_id: str) -> list[dict[str, Any]]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT o.id, o.restaurant_id, r.name AS restaurant_name, o.items_json,
                       o.total, o.eta_minutes, o.delivery_address, o.delivery_city,
                       o.placed_at, o.cancelled_at
                FROM orders o
                JOIN restaurants r ON r.id = o.restaurant_id
                WHERE o.user_id = %s
                ORDER BY o.placed_at DESC
                LIMIT 50
                """,
                (user_id,),
            )
            rows = cur.fetchall()
    return [_serialize_order(r) for r in rows]


def track_order(user_id: str, order_id: str) -> dict[str, Any]:
    clean_id = order_id.strip().upper()
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT o.id, o.restaurant_id, r.name AS restaurant_name, o.items_json,
                       o.total, o.eta_minutes, o.delivery_address, o.delivery_city,
                       o.placed_at, o.cancelled_at
                FROM orders o
                JOIN restaurants r ON r.id = o.restaurant_id
                WHERE o.id = %s AND o.user_id = %s
                """,
                (clean_id, user_id),
            )
            row = cur.fetchone()
            if not row:
                raise ServiceError("ORDER_NOT_FOUND", f"Order '{order_id}' not found.", status_code=404)
            cur.execute(
                """
                SELECT event_type, message, created_at
                FROM order_events
                WHERE order_id = %s
                ORDER BY created_at ASC, id ASC
                """,
                (row["id"],),
            )
            events = cur.fetchall()
    return _serialize_order(row, events=events)


def cancel_order(user_id: str, order_id: str, reason: str = "Cancelled by user") -> dict[str, Any]:
    clean_id = order_id.strip().upper()
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, placed_at, cancelled_at
                FROM orders
                WHERE id = %s AND user_id = %s
                FOR UPDATE
                """,
                (clean_id, user_id),
            )
            row = cur.fetchone()
            if not row:
                raise ServiceError("ORDER_NOT_FOUND", f"Order '{order_id}' not found.", status_code=404)

            live_status = compute_order_status(row["placed_at"], cancelled_at=row["cancelled_at"])
            if live_status == "CANCELLED":
                raise ServiceError("ALREADY_CANCELLED", "This order is already cancelled.", status_code=409)
            if not can_cancel_order(live_status):
                raise ServiceError(
                    "CANNOT_CANCEL",
                    f"Order cannot be cancelled while in status '{live_status}'. Cancellation is only allowed in PLACED or ACCEPTED.",
                    status_code=409,
                )

            cur.execute(
                "UPDATE orders SET status = 'CANCELLED', cancelled_at = NOW() WHERE id = %s AND user_id = %s",
                (row["id"], user_id),
            )
            cur.execute(
                """
                INSERT INTO order_events (order_id, event_type, message, metadata_json)
                VALUES (%s, 'CANCELLED', %s, %s)
                """,
                (row["id"], reason.strip() or "Cancelled by user", Jsonb({"previous_status": live_status})),
            )
        conn.commit()
    return track_order(user_id, clean_id)
