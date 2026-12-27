# Twiggy Genie

Order food from any AI assistant over MCP, with diet, allergen and budget rules enforced in code.

**Live app:** https://twiggy-genie-1nbz.onrender.com
([health](https://twiggy-genie-1nbz.onrender.com/health) ·
 [API docs](https://twiggy-genie-1nbz.onrender.com/docs))
**MCP endpoint:** https://twiggy-genie-1nbz.onrender.com/mcp

Built with Python, FastAPI, PostgreSQL (Supabase), the MCP Python SDK, LangGraph and Gemini. Development started on 25 December 2026.

## Get a test token

Run in PowerShell:

```powershell
$body = @{diet="veg"; allergens=@("peanuts"); city="Chennai"; budget=500} | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri https://twiggy-genie-1nbz.onrender.com/api/eval/token -ContentType "application/json" -Body $body
```

Each call creates a fresh test user. `diet` can be `veg`, `jain`, `eggetarian` or `nonveg`.

## Demo login

Placeholder: no shared demo account is configured. Create an account with the
browser sign-up flow; no demo password is committed to this repository.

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
| `GEMINI_MODEL` | Gemini model name, for example `gemini-2.5-flash` |
| `TWIGGY_MCP_URL` | Optional MCP URL override; local default is `http://127.0.0.1:$PORT/mcp` |
| `TWIGGY_EVAL_INPUT_USD_PER_MILLION` | Optional input-token price override for evaluation estimates |
| `TWIGGY_EVAL_OUTPUT_USD_PER_MILLION` | Optional output-token price override for evaluation estimates |

On Supabase, also run the SQL files in `supabase/migrations/` in the SQL Editor, oldest first.

Run tests with `python -m unittest discover -s tests -v`.

## Genie evaluation

Run the 40 sample intents against the real configured Gemini model:

```powershell
.\.venv\Scripts\python.exe -m evals.run --delay-seconds 10
```

The evaluator starts its own local API process using `evals/eval.sqlite3`; it
never uses the live database or the `DATABASE_URL` from `.env`. Every intent
gets a fresh eval-token user. The model key and name are read from `.env`; the
app clock is fixed to `2026-12-27T06:30:00Z`. A 10-second delay reduces provider
rate pressure. Use `--retry-failures` to retry failed intents; completed intents
are otherwise skipped. Gemini token usage and estimated standard-tier USD costs
are recorded per intent. Unknown models can be priced by setting both
`TWIGGY_EVAL_INPUT_USD_PER_MILLION` and
`TWIGGY_EVAL_OUTPUT_USD_PER_MILLION` in `.env`.

Progress is appended to `evals/progress.jsonl`; summaries and errors are
updated in `evals/results.json` and `evals/failures.jsonl`. Judging uses the
isolated database and observed MCP tool calls, not the assistant's prose. The
full-run report before the agent fix is preserved in
`evals/before-fixes-results.json`; the current latest-per-intent report is in
`evals/results.json`. Retry failures with
`.\.venv\Scripts\python.exe -m evals.run --retry-failures --delay-seconds 10`.

| Evaluation | Success | Violations | Avg. tool calls | Avg. latency (p50 / p95) | Tokens (input / output) | Estimated cost |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Before fix, 40 intents | 36/40 | 0 | 3.40 | 27.774s (18.892s / 66.390s) | 775,922 / 5,823 | $0.07992140 |
| After fix and retrying failures | 37/40 | 0 | 3.17 | 24.345s (17.027s / 66.390s) | 712,701 / 5,578 | $0.07350130 |

Quota errors: 0. Infrastructure errors: 0. The remaining agent failures are
intents 5, 15 and 29. The requested paneer biryani in Pune and chicken biryani
in Pune/Delhi are absent from those cities' dataset menus. The agent did not add
or order a substitute; the evaluator still expects a preview for these requests,
so they remain failures rather than being reported as passes. Cost is an
estimate for the latest recorded attempt per intent, not a provider invoice or
cumulative spend across retries.
The evaluation model was `gemini-3.5-flash-lite` (recorded in the run manifest).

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
| Genie chat API | Built; 40 real-model intents run locally, with 37/40 latest outcomes passing |
| Web chat page | Sign-up/login, profile, streaming chat and tool trace, live cart, guarded preview approval, and order-status polling every 10 seconds |
| Evals on sample intents | 40 run locally; 37/40 latest evaluation outcomes pass with 0 constraint violations |
| Preference memory from past orders (G2) | Not implemented |
| Server-pushed order tracking (G3) | Not implemented; the page polls the order API every 10 seconds |

## Known limits

- Chat memory and pending approvals are lost if the server restarts.
- The web app keeps its login and current order only for the browser tab session; order status is refreshed from the API every 10 seconds until delivery.
- An outside MCP client could call preview and then place without asking the user. The server cannot prove a person said yes.

## AI usage

See [AI_USAGE.md](AI_USAGE.md).