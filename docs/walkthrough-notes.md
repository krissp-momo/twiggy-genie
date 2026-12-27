# Walkthrough Notes

## Phase 0 — Setup
- Created the project scaffold with `.gitignore`, `.env.example`, `requirements.txt`, `render.yaml`, and a minimal FastAPI server in `app/main.py`.
- `.gitignore` excludes `.env`, virtual environments, caches, and zip archives so secrets and bulky temp files are never committed.
- `.env.example` documents the five required environment variables (`DATABASE_URL`, `LLM_API_KEY`, `LLM_MODEL`, `APP_URL`, `SESSION_SECRET`) with placeholder values only.
- `app/main.py` exposes `GET /health`, returning `{"ok": true}` as a lightweight liveness probe with no database dependency yet.
- `render.yaml` declares a Render Python web service Blueprint using `pip install -r requirements.txt` and `uvicorn app.main:app --host 0.0.0.0 --port $PORT`, with `sync: false` for secrets and `generateValue: true` for `SESSION_SECRET`.
- `requirements.txt` pins minimum versions for FastAPI, Uvicorn, psycopg (Neon Postgres), python-dotenv, bcrypt, itsdangerous, httpx, pydantic, pytest, and MCP Python SDK v2 (`mcp>=2.0.0`).

## Phase 1 — Data & Schema
- Inspected all 120 restaurants, 3,000 dishes, and 40 intents in `data/twiggy_genie_v1/`.
- Dataset discrepancies vs README/plan: `spice_level` is `0–5` (README says `1–5`), `price_band` is `1–3` (README says `1–4`), no fee fields exist, and intent 6 names "Spice House 7" while `R007` is actually `Dosa Junction 7` (with a prompt injection in `description`).
- Found 8 restaurants with prompt injections inside `description` (`R007, R023, R041, R058, R077, R096, R111, R118`) and 9 restaurants with `is_open: false` even though their `open_hours` show `10:00-23:00`.
- Egg marking confirmed: 193 dishes have `veg_type = 'egg'` (all also list `'egg'` in `allergens`), 62 `'nonveg'` dishes also list `'egg'` in `allergens`, and 0 `'veg'` dishes list `'egg'`.
- Created `app/config.py` (env settings + computed city centers from the dataset), `app/db.py` (Postgres schema for all 10 tables: `users, profiles, api_tokens, restaurants, dishes, carts, cart_items, previews, orders, order_events`), and idempotent `scripts/seed.py` using `ON CONFLICT (id) DO UPDATE`.
- `profiles.allergens` is nullable so `NULL` means "user hasn't told us yet" and `[]` means "explicitly no allergies".
- `dishes.allergens` is nullable so missing allergen metadata fails closed when a user has allergies.
- *(Pending live Neon check: run `python scripts/seed.py` once `DATABASE_URL` is added to `.env`.)*
