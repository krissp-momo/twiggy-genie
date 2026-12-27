# Twiggy Genie Architecture

## System Overview

```mermaid
flowchart LR
    UI["Web UI (app/static)<br/>HTML / CSS / JS"] -->|REST + SSE + Cookie| API["FastAPI App (app/main.py)<br/>/api  /health  /"]
    Inspector["External MCP Client / Inspector"] -->|Streamable HTTP + Bearer| MCP["MCP v2 Server (app/mcp_server.py)<br/>exact /mcp"]
    API --> Agent["Genie Agent (app/agent.py)<br/>Gemini / Groq Adapter"]
    Agent -->|HTTP JSON-RPC + Bearer<br/>(place_order stripped)| MCP
    Agent -->|429 retry + tool cap| LLM["Gemini or Groq API"]
    API --> Services["Shared Services (app/services.py)"]
    MCP --> Services
    Services --> Rules["Deterministic Rules (app/rules.py)"]
    Services --> DB["Neon Postgres (psycopg)<br/>10 tables"]
```

One FastAPI process serves the static frontend (`/`), REST API (`/api`), health probe (`/health`), and MCP Streamable HTTP endpoint (`/mcp`). The web agent talks to its own `/mcp` server over Bearer auth rather than bypassing it.

## Data Model (10 Postgres Tables)
- **`users`**: UUID id, unique email, `bcrypt` password hash, `is_eval` flag.
- **`profiles`**: user delivery address, city, lat/lng, `diet` (`jain|veg|eggetarian|nonveg`), nullable `allergens` (`NULL` = unknown, `[]` = explicitly none), `default_budget`, `spice_pref`.
- **`api_tokens`**: random `tg_...` bearer tokens stored as SHA-256 hex digest + display prefix + `revoked_at`.
- **`restaurants`**: IDs `R001`–`R120` preserved verbatim, coordinates, rating, `open_hours`, `is_open`, `price_band`, and `description` (stored but **never** exposed to API/MCP).
- **`dishes`**: IDs `D0001`–`D3000` preserved verbatim, `veg_type`, `jain_friendly`, `spice_level` (0–5), nullable `allergens` array, `price`, `prep_minutes`, `rating`.
- **`carts` & `cart_items`**: one cart per user, single `restaurant_id` per cart, positive item quantities.
- **`previews`**: `confirmation_id` bound to `user_id` + SHA-256 `cart_hash`, 5-minute `expires_at`, single-use `used_at`, `high_value_acked`.
- **`orders` & `order_events`**: immutable snapshot of ordered items/total/ETA/address, `placed_at`, `cancelled_at`, and audit trail.

## Confirmation Flow (Why `confirmation_id` Lives in Code)

```mermaid
sequenceDiagram
    participant U as User
    participant UI as Web UI
    participant A as Agent (Python)
    participant M as MCP /mcp
    participant DB as Postgres

    U->>UI: "Order veg dinner under 350, no peanuts"
    UI->>A: POST /api/chat/stream
    A->>M: search_restaurants / get_menu / add_to_cart / preview_order
    M->>DB: Validate rules, insert preview (5m TTL, cart_hash)
    alt total > ₹2,000 and not acked
        M-->>A: confirmation_id = null, requires_high_value_confirmation = true
        UI-->>U: High-Value Warning + "Approve" button
        U->>UI: Click Approve (or reply "yes")
        UI->>A: POST /api/chat/confirm (acknowledge_high_value=true)
        A->>M: preview_order(acknowledge_high_value=true)
        M-->>A: confirmation_id issued
    end
    UI-->>U: Preview Card + Safety Checklist + "Confirm Order" button
    U->>UI: Click Confirm Order (or reply clear "yes")
    UI->>A: POST /api/chat/confirm
    A->>M: place_order(confirmation_id)
    M->>DB: Verify user, unused, unexpired, cart_hash, recheck rules, mark used, create order
```

Because `place_order` is **stripped from the LLM's tool list** and **hard-blocked** inside `execute_mcp_tool`, prompt injections or model hallucinations cannot place an order. Only explicit user action triggers Python code to call `place_order` with a single-use, user- and cart-hash-bound `confirmation_id`.

## Guardrails (Code, Never Prompt-Only)
1. **Diet enforcement**: `jain` = `veg` + `jain_friendly`; `veg` = `veg` with no `egg` allergen; `eggetarian` = `veg` + `egg`; `nonveg` = all.
2. **Allergen fail-closed**: normalizes plurals/aliases (`peanuts` → `peanut`, `tree-nuts` → `tree_nut`, `prawns` → `shellfish`); blocks when dish allergen data is `None` for any allergic user; refuses unknown (`None`) user allergy state.
3. **Budget & high-value boundary**: total = sum(`price × qty`) (dataset defines no fees); effective budget = request budget else profile default; `total > 2000` requires second explicit confirmation (`2000` does not, `2001` does).
4. **Open hours & ETA**: evaluates both `is_open` and `open_hours` in `Asia/Kolkata`, including overnight windows (`18:00-02:00`); ETA = `prep_minutes + ceil(haversine_km × 4.0)`.
5. **Ownership isolation**: zero MCP tools accept `user_id`; identity comes exclusively from verified Bearer token; all cart/order/token queries filter by `user_id`.
6. **Prompt injection & XSS defense**: 8 dataset restaurants contain prompt injections in `description`; descriptions are never queried for API/MCP responses, and the frontend HTML-escapes all rendered strings.
7. **Order lifecycle**: status (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`) is derived from elapsed time; cancellation is permitted only in `PLACED` or `ACCEPTED`.

## Ask vs Act
- **Ask first (in one message)**: whenever `diet`, `allergies` (`NULL`, never assumed empty), `what to eat`, or `budget` are missing before searching — or when a cart-relative command like `"make it two"` arrives with an empty cart.
- **Act autonomously**: read-only search/menu lookup, adding/modifying/removing safe items in the user's cart, and generating `preview_order` snapshots.
- **Always confirm via code**: calling `place_order` (and acknowledging totals strictly above ₹2,000).

## Trade-offs & Decisions
- **In-memory chat history & pending preview state**: simple and zero-latency for a single Render instance; moving to Redis/Postgres would be the next step for multi-worker horizontal scaling.
- **Stateless Streamable HTTP (`stateless_http=True`, `json_response=True`)**: works cleanly with single-request HTTP clients, FastAPI lifespan, and Render free-tier restarts without losing session state mid-conversation.
- **Plain HTML/CSS/JS frontend**: zero build step, fast deploys, trivial XSS auditing via `escapeHtml`.
- **Direct REST adapters (`httpx`) for Gemini & Groq**: avoids heavyweight provider SDK conflicts and keeps 429 retry/backoff explicit in one function.
