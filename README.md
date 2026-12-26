# Twiggy Genie

Order food from any AI assistant over MCP, with diet, allergen and budget rules enforced in code.

**Live app:** https://YOUR-APP.onrender.com ([health](https://YOUR-APP.onrender.com/health) · [API docs](https://YOUR-APP.onrender.com/docs))
**MCP endpoint:** `https://YOUR-APP.onrender.com/mcp`

Built with Python, FastAPI, PostgreSQL (Supabase), the MCP Python SDK, LangGraph and Gemini. Development started on 25 December 2026.

## Get a test token 

Run in PowerShell:

```powershell
$body = @{diet="veg"; allergens=@("peanuts"); city="Chennai"; budget=500} | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri https://YOUR-APP.onrender.com/api/eval/token -ContentType "application/json" -Body $body
```

Each call creates a fresh test user. `diet` can be `veg`, `jain`, `eggetarian` or `nonveg`.

## Use it from an MCP client

Add this to your Claude Desktop or Cursor MCP settings, with your token:

```json
{
  "mcpServers": {
    "twiggy-genie": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "https://YOUR-APP.onrender.com/mcp",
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

| Variable | What it is |
| --- | --- |
| `DATABASE_URL` | PostgreSQL connection string |
| `GOOGLE_API_KEY` | Gemini API key, needed for chat |
| `GEMINI_MODEL` | For example `gemini-3.5-flash-lite` |

On Supabase, also run the SQL files in `supabase/migrations/` in the SQL Editor, oldest first.

Run tests with `python -m unittest discover -s tests -v`.

## Safety rules

- Never adds a dish with your allergen or one that breaks your diet.
- Closed restaurants cannot take orders.
- Ordering needs a confirmation id from a preview. It expires in 5 minutes and works once.
- Orders above ₹2,000 need a second approval.
- Restaurant descriptions are never returned by the menu or search tools.
- Totals are item prices only, with no delivery fee.

## Feature status

| Feature | Status |
| --- | --- |
| Login, profiles, test tokens | Done |
| Search, menus, cart, orders, status simulator | Done |
| MCP server | Done |
| Genie chat API | Built, tested with a fake model |
| Web chat page | Not yet |
| Evals on sample intents | Not yet |

## Known limits

- Chat memory and pending approvals are lost if the server restarts.
- An outside MCP client could call preview and then place without asking the user. The server cannot prove a person said yes.

## AI usage

See [AI_USAGE.md](AI_USAGE.md).