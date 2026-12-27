# Twiggy Genie

Safe, guardrail-enforced food discovery and ordering powered by FastAPI, Neon Postgres, MCP Python SDK v2 (`/mcp`), and a plain HTML/CSS/JS streaming web app.

## Live Link
- **App URL:** `<SET_AFTER_RENDER_DEPLOY>`
- **Health check:** `<SET_AFTER_RENDER_DEPLOY>/health`
- **MCP endpoint:** `<SET_AFTER_RENDER_DEPLOY>/mcp`

## Local Setup

1. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
2. Copy `.env.example` to `.env` and fill in your credentials (never commit `.env`):
   ```env
   DATABASE_URL=postgresql://user:password@host/dbname?sslmode=require
   LLM_API_KEY=your_gemini_or_groq_key
   LLM_MODEL=gemini-2.5-flash
   APP_URL=http://localhost:8000
   SESSION_SECRET=replace_with_a_long_random_string
   ```
3. Seed the database (idempotent — safe to run twice):
   ```bash
   python scripts/seed.py
   ```
   Expected output: `Seeded successfully: 120 restaurants, 3000 dishes.`
4. Start the server:
   ```bash
   uvicorn app.main:app --host 0.0.0.0 --port 8000
   ```
5. Run the test suite:
   ```bash
   pytest -v
   ```

## Test Logins
Create your own account via the **Sign up** tab in the UI, or generate an isolated eval user/token with the `curl` command below.

## Generate an MCP Bearer Token (`curl`)
```bash
curl -X POST "<APP_URL>/api/eval/token" \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":400}'
```

## MCP Client Configuration (Streamable HTTP, v2)
```json
{
  "mcpServers": {
    "twiggy-genie": {
      "url": "<APP_URL>/mcp",
      "headers": {
        "Authorization": "Bearer <YOUR_TOKEN>"
      }
    }
  }
}
```
Test via MCP Inspector CLI:
```bash
npx @modelcontextprotocol/inspector --cli <APP_URL>/mcp \
  --transport http \
  --header "Authorization: Bearer <YOUR_TOKEN>" \
  --method tools/list
```

## Feature Status
| Phase | Status | Notes |
| --- | --- | --- |
| Phase 0: Setup | Ready (deploy pending) | `.gitignore`, `.env.example`, `requirements.txt`, `render.yaml`, `GET /health` |
| Phase 1: Data & Schema | Ready (Neon seed pending) | 10 Postgres tables, idempotent `scripts/seed.py`, dataset in `data/twiggy_genie_v1/` |
| Phase 2: Rules Engine | Done (23 tests passing) | Diet, allergen normalization + missing-data fail-closed, budget, ₹2,000/₹2,001 boundary, IST overnight hours, haversine ETA |
| Phase 3: API & Auth | Done (live DB check pending) | bcrypt, signed HTTP-only cookie, SHA-256 bearer tokens, `POST /api/eval/token`, strict user ownership |
| Phase 4: MCP v2 Server | Done (live Inspector pending) | Exact `/mcp` path, 8 typed tools, zero `user_id` args, Render host allowlist, structured errors |
| Phase 5: Genie Web App | Done (live LLM check pending) | Streaming SSE chat, visible tool calls, `place_order` stripped from LLM, Confirm button, safety checklist, XSS escaping |
| Phase 6: Evals | Script ready (live run pending) | `evals/run_evals.py` evaluates DB state & tool calls across 25–40 intents |
| Phase 7: Docs & Ship | Draft ready (live smoke pending) | `README.md`, `ARCHITECTURE.md`, `docs/walkthrough-notes.md` |

## Eval Results
Run after deploying or setting `.env`:
```bash
python evals/run_evals.py --url <APP_URL> --count 30
```
*(Live metrics will be filled in here after running against Neon Postgres + configured `LLM_API_KEY`.)*

## Dataset Findings
- `spice_level` in `dishes.json` ranges from **0 to 5** (dataset README says 1–5).
- `price_band` in `restaurants.json` ranges from **1 to 3** (dataset README says 1–4).
- No fee fields exist in the dataset, so order total = sum of `price × quantity`.
- 8 restaurants contain prompt injections in `description` (`R007, R023, R041, R058, R077, R096, R111, R118`) — descriptions are never returned by API/MCP tools.
- 9 restaurants have `is_open: false` even though their `open_hours` say `10:00-23:00` — both flags are checked.
- Egg marking: 193 dishes have `veg_type = 'egg'` (all also list `'egg'` in `allergens`), and 62 `'nonveg'` dishes also list `'egg'` in `allergens`.

## AI Usage Log
- Built with Antigravity AI coding assistant (architecture, FastAPI/Postgres implementation, MCP v2 server after inspecting installed `mcp` 2.4.1 source, deterministic rules engine, unit tests, static web UI, eval harness, and documentation).
- All credentials, accounts, deployments, and final review remain user-controlled.
