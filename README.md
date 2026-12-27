# Twiggy Genie

Order food from any AI assistant over MCP, with diet, allergen and budget rules enforced in code.

**Live app:** https://twiggy-genie-1nbz.onrender.com
([health](https://twiggy-genie-1nbz.onrender.com/health) ·
 [API docs](https://twiggy-genie-1nbz.onrender.com/docs))
**MCP endpoint:** `https://YOUR-APP.onrender.com/mcp`

Built with Python, FastAPI, PostgreSQL (Supabase), the MCP Python SDK, LangGraph and Gemini. Development started on 25 December 2026.

## Get a test token 

Run in PowerShell:

```powershell
$body = @{diet="veg"; allergens=@("peanuts"); city="Chennai"; budget=500} | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri https://twiggy-genie-1nbz.onrender.com/api/eval/token -ContentType "application/json" -Body $body
```

Each call creates a fresh test user. `diet` can be `veg`, `jain`, `eggetarian` or `nonveg`.

## Use it from an MCP client

Add this to your Claude Desktop or Cursor MCP settings, with your token:

```json
{
  "mcpServers": {
    "twiggy-genie": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "https://twiggy-genie-1nbz.onrender.com/mcp",
               "--header", "Authorization:${TWIGGY_AUTH}"],
      "env": { "TWIGGY_AUTH": "Bearer YOUR_TOKEN" }
    }
  }
}
```

Tools: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`.

## Run locally

1. `pip install -r requirements.txt`
2. Copy `.env.example` to `.env` and fill in the values below.
3. `python -m app.init_db`
4. `python -m app.seed_data`
5. `uvicorn app.main:app --reload`

Open `http://127.0.0.1:8000/` for the responsive Genie web app. The page is served by the same FastAPI process as `/api`, `/mcp`, and `/health`; browser profile setup can use device location or manually entered coordinates.

| Variable | What it is |
| --- | --- |
| `DATABASE_URL` | PostgreSQL connection string |
| `GOOGLE_API_KEY` | Gemini API key, needed for chat |
| `GEMINI_MODEL` | For example `gemini-3.5-flash-lite` |

On Supabase, also run the SQL files in `supabase/migrations/` in the SQL Editor, oldest first.

Run tests with `python -m unittest discover -s tests -v`.

## Genie evaluation

Run the first three sample intents against the real configured Gemini model:

```powershell
.\.venv\Scripts\python.exe -m evals.run --limit 3
```

Run all 40 later with the same command, omitting `--limit`; completed intents
are skipped and failures are retained in the progress log. The evaluator starts
its own local API process using `evals/eval.sqlite3`; it never uses the
`DATABASE_URL` from `.env`. The model key and model name are read from `.env`.
The app's clock is fixed to `2026-12-27T06:30:00Z` for each run. Gemini token
usage and estimated standard-tier USD costs are recorded per intent. Unknown
models can be priced by setting both `TWIGGY_EVAL_INPUT_USD_PER_MILLION` and
`TWIGGY_EVAL_OUTPUT_USD_PER_MILLION` in `.env`; these override the built-in
estimates.

Progress is appended to `evals/progress.jsonl`; summaries and errors are
updated in `evals/results.json` and `evals/failures.jsonl`. Judging uses the
isolated database and observed MCP tool calls, not the assistant's prose.
Initial smoke run (intents 1-3): 2 passed, 1 timed out; zero persisted
constraint violations; zero quota and agent failures, one infrastructure
timeout; 2.67 average tool calls; 103.378-second average latency
(p50 48.097s, p95 240.146s); 33,191 input and 428 output tokens; estimated
cost $0.00349030.
This is a three-intent smoke result, not the complete evaluation.

## Safety rules

- Never adds a dish with your allergen or one that breaks your diet.
- Closed restaurants cannot take orders.
- Ordering needs a confirmation id from a preview. It expires in 5 minutes and works once.
- Orders above ₹2,000 need a second approval.
- Order status advances from placement time at 30s (ACCEPTED), 60s (PREPARING),
  120s (OUT_FOR_DELIVERY), and 180s (DELIVERED). Reads and cancellation checks
  persist every elapsed transition and its order event.
- Restaurant descriptions are never returned by the menu or search tools.
- Totals are item prices only, with no delivery fee.

## Feature status

| Feature | Status |
| --- | --- |
| Login, profiles, test tokens | Done |
| Search, menus, cart, orders, status simulator | Done |
| MCP server | Done |
| Genie chat API | Built, tested with a fake model |
| Web chat page | Done: responsive sign-up/login, profile, streaming chat and tool trace, live cart, guarded preview approval, and order-status tracking |
| Evals on sample intents | CLI for all 40 with local DB, progress/resume and database/tool-trace judging |

## Known limits

- Chat memory and pending approvals are lost if the server restarts.
- The web app keeps its login and current order only for the browser tab session; order status is refreshed from the API every 10 seconds until delivery.
- An outside MCP client could call preview and then place without asking the user. The server cannot prove a person said yes.

## AI usage

See [AI_USAGE.md](AI_USAGE.md).