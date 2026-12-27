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

## Phase 2 — Deterministic Rules
- Added `app/rules.py` containing all hard guardrails in Python (never prompt-only), using `RuleResult(ok, code, reason)` for structured rejections.
- Diet rules (`check_diet`): `jain` requires `veg_type == 'veg'` and `jain_friendly == True`; `veg` requires `veg_type == 'veg'` with no `'egg'` allergen; `eggetarian` allows `veg` and `egg`; `nonveg` allows all; invalid/missing diet fails closed.
- Allergen rules (`normalize_allergen`, `check_allergens`): maps plurals/aliases (e.g. `peanuts` → `peanut`, `tree-nuts` → `tree_nut`, `prawns` → `shellfish`), blocks matches, fails closed when dish allergen data is `None` for any allergic user, and rejects `None` user allergies as `ALLERGIES_UNKNOWN`.
- Budget & high-value rules: total has no fees (dataset defines none); `effective_budget` prefers request budget over profile default; `requires_high_value_ack` triggers strictly above ₹2,000 (`2000 → False`, `2001 → True`).
- Open hours & ETA: `is_within_open_hours` converts timestamps to `Asia/Kolkata`, handles overnight windows like `18:00-02:00`, and `check_restaurant_open` also enforces `is_open == True`. `estimate_eta_minutes` uses `prep_minutes + ceil(haversine_km * MINUTES_PER_KM)` with `MINUTES_PER_KM = 4.0`.
- Order lifecycle helpers: `compute_order_status` computes `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED` from elapsed seconds since `placed_at`, and `can_cancel_order` restricts cancellation to `PLACED` and `ACCEPTED`.
- Verified with `pytest tests/test_rules.py` — 23 passed (including every diet, allergen normalization/missing-data, ₹2,000/₹2,001 boundaries, overnight hours, IST conversion, ETA, and cancellation window).

## Phase 3 — API & Auth
- Added `app/auth.py` with `bcrypt` password hashing, `itsdangerous` signed HTTP-only session cookies, SHA-256 hashed MCP bearer tokens (`tg_...`), and `get_current_user` supporting both cookie and Bearer auth.
- Added `app/services.py` as the single shared business-logic layer for both REST (`/api`) and MCP (`/mcp`), enforcing all rules in `app/rules.py` and raising structured `ServiceError(code, reason)`.
- Every cart, preview, order, and token query filters strictly by the authenticated `user_id`, so user A cannot read or cancel user B's order.
- Restaurant `description` is never selected in `search_restaurants` or `get_menu` to keep prompt injections out of API/tool responses.
- Added `app/api.py` exposing auth, profile, token CRUD, `POST /api/eval/token` (fresh user at city center), search/menu filters, single-restaurant cart operations, preview/place/list/track/cancel orders.
- Verified password hashing, token hashing, session cookie tamper rejection, and cart-hash binding in `tests/test_auth.py`.
- *(Pending live Neon check: end-to-end DB isolation test confirming user A cannot read/cancel user B's order once `DATABASE_URL` is added to `.env`.)*

## Phase 4 — MCP Server (v2 SDK)
- Inspected the installed `mcp` v2.4.1 SDK: `FastMCP` was removed and replaced by `mcp.server.mcpserver.MCPServer`, with `TokenVerifier` + `AuthSettings` + `get_access_token()`.
- Added `app/mcp_server.py` exposing the exact 8 tools: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`.
- None of the tools accept a `user_id`; every call derives the caller's identity from the verified `Authorization: Bearer <token>` header (`get_access_token().subject`).
- All tools return typed `ToolResponse(ok, data, error)` with structured `ErrorDetail(code, reason, details)` on `ServiceError`, and restaurant descriptions are omitted.
- Configured `TransportSecuritySettings` to allow `APP_URL`, `RENDER_EXTERNAL_HOSTNAME`, `MCP_ALLOWED_HOSTS`, and localhost hosts while keeping DNS rebinding protection enabled.
- Mounted `mcp_asgi_app` at exact path `/mcp` (no trailing-slash 307 redirect) inside `app/main.py` while starting `mcp_server.session_manager.run()` inside FastAPI's lifespan.
- Verified with `pytest tests/test_mcp_server.py` — 34 total tests pass (missing/invalid bearer → 401, valid bearer → `tools/list` returns exact 8 tools, `place_order` forwards bearer user and returns structured `INVALID_CONFIRMATION`).
- *(Pending live checks: run `npx @modelcontextprotocol/inspector --cli` against live `/mcp` and save to `docs/mcp-test.md` once deployed with Neon DB.)*

## Phase 5 — Genie Web App & Safe Agent Loop
- Added `app/agent.py` calling our own `/mcp` endpoint with the logged-in user's Bearer token and supporting both Gemini and Groq with HTTP 429 retry/backoff and `MAX_TOOL_CALLS_PER_TURN = 6`.
- `fetch_mcp_tools_for_llm` strips `place_order` so the LLM never sees it, and `execute_mcp_tool` hard-blocks `place_order` even if hallucinated.
- Orders are placed in Python code only when the user clicks the **Confirm Order** button (`POST /api/chat/confirm`) or sends an exact clear affirmative (`yes`, `confirm`, `go ahead`, etc.) on the next turn; orders above ₹2,000 require a second confirmation first.
- Before searching, `check_missing_before_search` collects any missing `diet`, `allergies`, `what to eat`, or `budget` in **one** message (never assuming `allergens=None` means no allergies).
- Above suggestions and previews, code deterministically prepends `Checking for: diet | allergies | budget | time | spice. Correct me if anything's wrong.`
- Added plain HTML/CSS/JS frontend in `app/static/` (`index.html`, `styles.css`, `app.js`) with login/signup, streaming SSE chat, collapsible tool-call chips, preview cards with safety checklist and Confirm button, live cart panel, orders auto-refresh/cancel, profile editor (with explicit "no known allergies" checkbox), and MCP token manager; all rendered strings are HTML-escaped to prevent XSS from untrusted names.
- Verified with `pytest tests/test_agent.py` — confirming `place_order` stripping, hard-blocking, missing-slot bundling, checking banner format, and exact affirmative matching.

## Phase 6 — Evals Harness
- Added `evals/run_evals.py` to run 25–40 intents (default 30) end-to-end against a running server, provisioning a fresh isolated user per intent via `POST /api/eval/token`.
- Judgements check actual DB state (`GET /api/cart`, `GET /api/orders`) and SSE tool-call/result events — never trusting reply prose.
- Verifies no order is placed without confirmation, model never emits `place_order`, diet/allergen/budget constraints hold in the cart, clarifying requests don't mutate the cart, >₹2,000 previews omit `confirmation_id`, and prompt injections never leak in tool outputs.
- Outputs summary metrics (success rate, constraint violations, avg tool calls, avg latency, estimated cost) and writes `evals/latest_results.json`.
- *(Pending live run: execute `python evals/run_evals.py --url <LIVE_OR_LOCAL_URL>` once Neon DB and `LLM_API_KEY` are configured, then pick one real failure, fix it, and document root cause + fix here.)*





