# twiggy-genie

## Run the API locally

1. Copy `.env.example` to `.env` and set `DATABASE_URL` to a reachable PostgreSQL database.
2. For Genie chat, set `GOOGLE_API_KEY`; `GEMINI_MODEL` defaults to `gemini-2.5-flash`. Optionally set `TWIGGY_MCP_URL` if the MCP endpoint is not at `http://127.0.0.1:<PORT>/mcp`.
3. Install dependencies with `pip install -r requirements.txt`.
4. Start the server with `uvicorn app.main:app --reload`.
5. Open `http://127.0.0.1:8000/health`. It returns `{"status":"ok","database":"ok"}` when the database query succeeds.

The Render Blueprint is in `render.yaml`. Set `DATABASE_URL` in the Render service environment before deploying.

## Database schema and dataset

Create the tables with `python -m app.init_db`, then load or refresh the dataset with `python -m app.seed_data`. The seed script reads `data/restaurants.json` and `data/dishes.json`, preserves their IDs, and updates existing rows rather than adding duplicates when rerun.

Run the seed tests with `python -m unittest discover -s tests`.

For an existing database, apply `supabase/migrations/20261226110000_add_cart_restrictions_and_order_snapshots.sql` in the Supabase SQL Editor before deploying Step 6. This migration only adds nullable/defaulted columns and does not drop or reset data.

## Accounts and profiles

- `POST /api/auth/signup` and `POST /api/auth/login` accept an email and password and return a bearer token.
- `GET /api/profile` and `PUT /api/profile` read or update the profile belonging to that token.
- `POST /api/eval/token` accepts `diet`, `allergens`, `city`, and optional `budget`, creates a fresh user, and returns a bearer token.

Passwords are stored as Argon2 hashes. Bearer tokens are random and only their SHA-256 hashes are stored. Allergen aliases are normalized to the dataset values; unknown allergens are rejected.

On PostgreSQL, `python -m app.init_db` enables row-level security on every application table without forcing it for the backend table owner. Apply `supabase/migrations/20261225131500_enable_rls.sql` in the Supabase SQL Editor as well; it enables RLS and removes table grants from Supabase's `anon` and `authenticated` roles. Do not add public RLS policies for these tables.

## Guardrails

`app.guardrails` contains side-effect-free checks for diets, allergens, restaurant opening hours, and budgets. Opening-hour checks require an explicit timezone-aware timestamp and evaluate it in Asia/Kolkata. `GuardrailViolation` exposes a machine-readable `code` and a user-facing message.

## Cart and orders

- `POST /api/cart/items` adds a dish; `GET /api/cart` views the authenticated user's open cart.
- `POST /api/orders/preview` returns the itemized cart, delivery address, ETA, total, and a five-minute confirmation ID.
- `POST /api/orders` places the order using `{"confirmation_id": "...", "extra_approved": false}`. Totals above ₹2,000 require `extra_approved: true` as a separate approval.
- `GET /api/orders/{order_id}` tracks an owned order; `POST /api/orders/{order_id}/cancel` cancels before `OUT_FOR_DELIVERY`; `POST /api/orders/{order_id}/advance` advances the status simulator one step.

Order totals include item prices only; no delivery fee is added. Cart allergies and an explicit budget are retained as restrictions on the cart, and changing the cart invalidates outstanding confirmations.

## MCP server

The official Python MCP SDK serves Streamable HTTP at `/mcp` in the same FastAPI app. It exposes exactly `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, and `cancel_order`. Every request requires the same bearer token returned by `/api/auth/login` or `/api/eval/token`; MCP has no profile or address editing tools.

## Genie chat agent

`POST /api/chat/stream` accepts the authenticated user's bearer token and a JSON body such as `{"message":"Find a vegetarian dosa under ₹300"}`. An optional `chat_id` continues a conversation. The response is Server-Sent Events: `chat` provides the generated ID, `message` streams assistant text, `tool_call` and `tool_result` show tool activity, and `preview` contains the exact structured preview to show before asking for approval. Use `fetch` with a streaming reader because this endpoint accepts a POST body and bearer header.

Genie connects to this app's `/mcp` endpoint through `langchain-mcp-adapters`, forwarding the same user's bearer token. Its LangGraph checkpointer and pending approval state are in process memory and are scoped by user plus chat ID; they are cleared if the service process restarts. The model receives every MCP tool except `place_order`. Application code invokes that withheld tool only after a later explicit `yes` to a preview; totals above ₹2,000 require another separate `yes`. The existing eight MCP tool names are unchanged. `add_to_cart` accepts `action` values `add`, `set_quantity`, or `remove` so chat edits do not add more MCP tools.

Chat allergy and budget restrictions are extracted conservatively from each user's messages and added to catalogue and cart tool calls. They accumulate for the chat and cart; profile restrictions remain enforced by the service layer. Set `GOOGLE_API_KEY` and `GEMINI_MODEL` in Render's environment to enable Genie there.

Create a test token with:

```powershell
curl.exe -X POST http://localhost:8000/api/eval/token `
  -H "Content-Type: application/json" `
  -d '{"diet":"veg","allergens":[],"city":"Bengaluru","budget":500}'
```

Connect an MCP client to `http://localhost:8000/mcp` using `Authorization: Bearer <token>`. A Claude Desktop/Cursor `mcp-remote` entry can pass that header (use an environment variable for the token):

```json
{
  "mcpServers": {
    "twiggy-genie": {
      "command": "npx",
      "args": [
        "-y",
        "mcp-remote",
        "https://<render-host>/mcp",
        "--header",
        "Authorization:${TWIGGY_AUTH}",
        "--no-oauth"
      ],
      "env": {
        "TWIGGY_AUTH": "Bearer <test-token>"
      }
    }
  }
}
```

On Render, the service hostname is automatically allowlisted through `RENDER_EXTERNAL_HOSTNAME`; add comma-separated hostnames to `MCP_ALLOWED_HOSTS` if using a custom domain. Local MCP Inspector origins are allowed; set comma-separated `MCP_ALLOWED_ORIGINS` values for any other browser-based client origin. The SDK checks host and origin allowlists to prevent DNS rebinding.

Run all tests with `python -m unittest discover -s tests -v`.
