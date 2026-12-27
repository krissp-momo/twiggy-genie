# Walkthrough Notes

## Phase 0 — Setup
- Created the project scaffold with `.gitignore`, `.env.example`, `requirements.txt`, `render.yaml`, and a minimal FastAPI server in `app/main.py`.
- `.gitignore` excludes `.env`, virtual environments, caches, and zip archives so secrets and bulky temp files are never committed.
- `.env.example` documents the five required environment variables (`DATABASE_URL`, `LLM_API_KEY`, `LLM_MODEL`, `APP_URL`, `SESSION_SECRET`) with placeholder values only.
- `app/main.py` exposes `GET /health`, returning `{"ok": true}` as a lightweight liveness probe with no database dependency yet.
- `render.yaml` declares a Render Python web service Blueprint using `pip install -r requirements.txt` and `uvicorn app.main:app --host 0.0.0.0 --port $PORT`, with `sync: false` for secrets and `generateValue: true` for `SESSION_SECRET`.
- `requirements.txt` pins minimum versions for FastAPI, Uvicorn, psycopg (Neon Postgres), python-dotenv, bcrypt, itsdangerous, httpx, pydantic, pytest, and MCP Python SDK v2 (`mcp>=2.0.0`).
