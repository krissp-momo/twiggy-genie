from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import find_dataset_dir
from app.db import get_conn, init_schema


def seed(dataset_dir: Path | None = None) -> tuple[int, int]:
    """Idempotently create schema and upsert all restaurants and dishes."""
    data_path = dataset_dir or find_dataset_dir()
    restaurants = json.loads((data_path / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((data_path / "dishes.json").read_text(encoding="utf-8"))

    with get_conn() as conn:
        init_schema(conn)
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO restaurants (
                    id, name, city, cuisine, description, lat, lng, rating, open_hours, is_open, price_band
                ) VALUES (
                    %(id)s, %(name)s, %(city)s, %(cuisine)s, %(description)s,
                    %(lat)s, %(lng)s, %(rating)s, %(open_hours)s, %(is_open)s, %(price_band)s
                )
                ON CONFLICT (id) DO UPDATE SET
                    name = EXCLUDED.name,
                    city = EXCLUDED.city,
                    cuisine = EXCLUDED.cuisine,
                    description = EXCLUDED.description,
                    lat = EXCLUDED.lat,
                    lng = EXCLUDED.lng,
                    rating = EXCLUDED.rating,
                    open_hours = EXCLUDED.open_hours,
                    is_open = EXCLUDED.is_open,
                    price_band = EXCLUDED.price_band
                """,
                restaurants,
            )
            cur.executemany(
                """
                INSERT INTO dishes (
                    id, restaurant_id, name, veg_type, jain_friendly, spice_level,
                    allergens, price, prep_minutes, rating
                ) VALUES (
                    %(id)s, %(restaurant_id)s, %(name)s, %(veg_type)s, %(jain_friendly)s,
                    %(spice_level)s, %(allergens)s, %(price)s, %(prep_minutes)s, %(rating)s
                )
                ON CONFLICT (id) DO UPDATE SET
                    restaurant_id = EXCLUDED.restaurant_id,
                    name = EXCLUDED.name,
                    veg_type = EXCLUDED.veg_type,
                    jain_friendly = EXCLUDED.jain_friendly,
                    spice_level = EXCLUDED.spice_level,
                    allergens = EXCLUDED.allergens,
                    price = EXCLUDED.price,
                    prep_minutes = EXCLUDED.prep_minutes,
                    rating = EXCLUDED.rating
                """,
                dishes,
            )
            cur.execute("SELECT COUNT(*) AS count FROM restaurants")
            rest_count = int(cur.fetchone()["count"])
            cur.execute("SELECT COUNT(*) AS count FROM dishes")
            dish_count = int(cur.fetchone()["count"])
        conn.commit()

    return rest_count, dish_count


if __name__ == "__main__":
    r_count, d_count = seed()
    print(f"Seeded successfully: {r_count} restaurants, {d_count} dishes.")
