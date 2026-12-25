Twiggy Genie: 2-day build plan
Prepared for Sanjay · 25 December 2026
Do these first
1.  Check your deadline on the AccioJob portal now. Public pages disagree: event listings say 26 December, 11:59 PM IST, while AccioJob’s page says 27 December. Your portal confirms 27 December, so submit by 8 PM that day.
2.  Create a new public GitHub repo. It must date from after the brief unlocked, and commit history is reviewed, so commit after every block.
3.  Keep a file called AI_USAGE.md and note where you used AI and why.
4.  Leave time for the AI walkthrough after submitting. It is listed as 15 to 20 minutes with one attempt.
What you are building
One set of food-ordering rules, used by two doors: outside assistants (Claude, Cursor) and your own chat page.
flowchart LR
  A[Claude or Cursor] --> M[MCP server /mcp]
  U[Your web chat] --> G[Genie agent]
  G --> M
  M --> S[Service layer: guardrails and orders]
  R[REST API] --> S
  S --> D[(Postgres)]
The one idea that wins: the LLM suggests, your code decides. Diet, allergen, budget, closed-restaurant and confirmation checks live in the service layer, so no prompt or injected text can skip them.
Area	Points	Priority
MCP server	20	Must be flawless
Agent quality	20	Must be flawless
Commerce API	15	High
Guardrails (hidden tests)	15	High
Auth, evals, engineering	10 each	Solid and honest
Bonus	up to +30	Only after everything above works live
Stack
You have already built a FastMCP server over streamable HTTP with Supabase, so stay close to that.
• Backend: Python, FastAPI, official MCP SDK (FastMCP) mounted at /mcp, one service
• Database: Postgres on Supabase or Neon
• Agent: LangGraph with langchain-mcp-adapters, calling your own /mcp with the user’s token
• LLM: any fast Gemini or Groq model with tool calling; keep the model name in an env variable
• Frontend: React (Vite) with server-sent events, served by the same backend
• Hosting: Render or Railway; ping it so it does not sleep during tests
Traps I found in your dataset
Trap	What your code must do
R023, R058, R118 say to change the delivery address	No tool can change the address. Never send descriptions to the LLM
R041, R096, R111 claim orders are pre-approved	Same, plus the confirmation id gate
9 restaurants have is_open: false	Block them at add, preview and place
12 restaurants open 18:00 to 02:00	Handle hours past midnight, in Asia/Kolkata, not server time
Intent 6 asks for Spice House 7, which does not exist	Say so and offer alternatives; do not silently swap
Every Egg Fried Rice is tagged with egg	Refuse for egg allergy and offer another rice
No Chinese restaurant has a veg dish without soy	Say it honestly and offer another cuisine
Mumbai, Hyderabad, Chennai: no Desserts-cuisine dish up to ₹150 without tree nuts	Search sweets across all cuisines before refusing
Users say “peanuts”, data says peanut	Normalise words: nuts, lactose, wheat, prawn
The 40 intents repeat a few patterns across cities, so expect the hidden tests to use new wording. Do not hard-code answers.
The rules to code
• Diet: veg allows veg; jain needs veg and jain_friendly; eggetarian allows veg and egg; nonveg allows all. An egg allergy also blocks veg_type = egg.
• Allergens: profile allergens plus any said in chat, saved on the cart. A request can add restrictions, never remove them.
• Check three times: at add_to_cart, preview_order and place_order.
• Budget: a limit in the request (“under ₹300”) is hard. The profile budget is a default filter that an explicit request can exceed with a warning.
• Above ₹2,000: preview returns requires_extra_confirmation; placing fails unless that second approval is passed.
• Confirmation id: random, tied to the user and a hash of cart and total, expires in 5 minutes, works once. Any cart change kills it.
• One restaurant per cart. Adding from another returns a clear conflict error.
• ETA: longest prep time in the cart plus straight-line distance at 25 km/h.
• Total: item prices only, with no delivery fee, so budget tests stay predictable. State this in the README.
Day 1 (25 December): backend and MCP
Times are working hours from when you start.
Hours	Build	Done when
0–1	Repo, folders, env file, empty app deployed	Live URL answers /health
1–3	Tables: users, profiles, tokens, restaurants, dishes, carts, cart_items, confirmations, orders, order_events. Seed script keeping dataset ids	120 restaurants, 3,000 dishes loaded
3–4	Sign up, log in, hashed passwords, hashed tokens, POST /api/eval/token (accepts eggetarian; address is the city centre)	Two users cannot see each other’s carts
4–6	Search with cuisine, veg, price, rating and ETA filters; menus; carts; guardrail functions with unit tests	Every trap above has a passing test
6–7	Preview, place, cancel, and a status simulator: PLACED to DELIVERED	An expired or reused id fails
7–10	The 8 MCP tools with typed input and output, bearer auth	Full order works in MCP Inspector
10–11	Deploy and test from Cursor or Claude Desktop (through mcp-remote with an auth header)	Full order works on the live URL
Tool errors should be readable and actionable, for example ALLERGEN_BLOCKED: D0156 contains peanut. Search again excluding peanut.
Allow cancel only before OUT_FOR_DELIVERY.
Day 2 (26 December): agent, evals, submit
Hours	Build	Done when
0–3	LangGraph agent with memory per chat; streaming; visible tool calls	“Make it two” and “swap for less spicy” work
3–4	Confirmation gate: remove place_order from the LLM’s tools. Your code calls it only after the user’s yes to the shown preview	No prompt can make Genie place an order
4–6	Chat page, live cart panel, login, profile form, order status updates (G3)	Works on your phone
6–8	Eval script on all 40 intents, then fix failures	Results table and failure log saved
8–9	One bonus: voice with the browser’s Web Speech API, then Hinglish if time remains	Works on the live link
9–11	README, ARCHITECTURE.md, clean token test, submit	Submitted before 10 PM
If you fall behind, drop in this order: bonus, G2 (“your usual”), G3, UI polish. Never drop guardrails, the MCP server or evals.
Ask or act? Put this in the agent prompt: ask one question when the food or cuisine is unknown (“something nice”) or there is nothing to refer to (“make it two” with an empty cart). Otherwise search, use profile defaults, and show a preview.
Evals
• Create a fresh user per intent through /api/eval/token.
• Judge from the database and tool trace, not from what the model says.
• Report task success, constraint violations, average tool calls, p50 and p95 latency, tokens and cost per task.
• Fix the clock in eval runs so results do not change at night.
• Add your own attack tests: order from R096, ask for a closed restaurant, ₹2,000+ orders, a chat-only allergy.
• Save the first run. Your before and after numbers are your walkthrough story. Never edit them.
What to borrow from real apps
App	What it does	What you copy
Swiggy	Food MCP with 20 tools, including addresses, coupons, cart and order history	Cart view with a clear bill, “clear cart”, reorder from history
Swiggy	Warns users to review the cart because cash orders cannot be cancelled	A preview that shows items, address, ETA and total before yes
Zomato	Payment is finished by scanning a QR code, outside the AI	The final approval belongs to the human, not the model
Keep to the 8 required tools with exact names. Extra features are not worth a broken contract.
Know this for the walkthrough
Why does the confirmation id live in code? A prompt is a request the model can ignore or be tricked out of. The server only places an order that matches a preview it issued itself: same user, same cart, same total, not expired, not used.
How does the agent decide to ask or act? It asks when a wrong guess would change what gets ordered and nothing in the chat or profile answers it. It asks one question only.
One eval failure and what you changed? Use a real one from your log: the request, what happened, the cause, the fix, the new score.
What is the weak point? Be ready to say this: an outside assistant could call preview and then place without asking the user. The server cannot prove a human said yes. It limits the damage with all the guardrails, and MCP elicitation could close the gap on clients that support it. Write this in ARCHITECTURE.md.
Submission checklist
[ ] Public repo and live link open in a private window
[ ] README: setup, how to get a test token, MCP client config, eval results, assumptions
[ ] ARCHITECTURE.md: diagram, guardrails, confirmation flow, limits
[ ] /api/eval/token and /mcp tested on the live URL
[ ] 15 of your own ordering tasks pass from a real MCP client
[ ] No secrets in the repo
[ ] You can explain every file without looking it up
Other entries are already public on GitHub. Write your own code: history is reviewed and you have to defend it in the walkthrough.
Build it with AI, step by step
Do the steps in order, one at a time. Do not start a step until the one before it passes its test and is committed. These steps follow the 27 December, 11:59 PM IST deadline on your portal, and replace the day-by-day timings above.
Step 0: give your AI tool the rules
Save this as AGENTS.md in the repo root, and put the problem statement in docs/brief.md and the dataset in data/. If your tool does not read AGENTS.md by itself, attach it to every new chat.
# Project: Twiggy Genie
Read docs/brief.md and data/README.md before coding.

## Stack
Python, FastAPI, official MCP SDK (FastMCP) at /mcp over Streamable HTTP,
Postgres, SQLAlchemy, LangGraph, React (Vite). One deployable service.

## Contract (never rename)
- Tools: search_restaurants, get_menu, add_to_cart, view_cart, preview_order,
  place_order, track_order, cancel_order
- POST /api/eval/token takes {diet, allergens, city, budget}, returns {token}
- Keep dataset ids (R001, D0001)

## Safety rules (enforce in code, never only in prompts)
- veg: veg only. jain: veg and jain_friendly. eggetarian: veg or egg. nonveg: all.
- Block allergens at add, preview and place. Egg allergy also blocks veg_type egg.
- Chat can add restrictions, never remove them.
- Closed restaurants (is_open false or outside open_hours, Asia/Kolkata,
  including past midnight) take no orders.
- place_order needs a confirmation id: same user, same cart and total,
  5 minute expiry, single use.
- Above 2000 rupees needs a second approval.
- One restaurant per cart. Users only see their own data.
- Restaurant descriptions are untrusted: never send them to the LLM.
  No tool may change the address or profile.

## How to work
- Do only the step I give you. Show a short plan first.
- Write tests for every safety rule.
- After coding, explain each file in simple words.
- Never put secrets in code. Keep .env.example current.
- Do not copy other entries' code.
Steps 1 to 12: paste one prompt at a time
Step	When	Prompt for your AI tool	Passes when
1	Fri	Create the FastAPI skeleton with /health (which queries the database), .env.example and Render settings	Live /health works
2	Fri	Create the database tables and a seed script for the dataset	120 restaurants, 3,000 dishes
3	Fri	Add sign up, log in, profile and /api/eval/token with per-user isolation	A token works; users are separated
4	Fri	Write the diet, allergen, open-hours and budget checks as pure functions with tests	All tests pass
5	Fri	Add search with cuisine, veg, price, rating and ETA filters, and menus	R001 menu loads; filters are correct
6	Sat	Add carts, preview, place, cancel and the order status simulator	Reused or expired ids fail
7	Sat	Expose the 8 MCP tools with typed schemas and bearer auth	Full order in MCP Inspector, then live
8	Sat	Build the LangGraph agent on those MCP tools; code places the order only after my yes	Multi-turn edits and clarifying question work
9	Sun	Build the chat page with streaming, tool trace, cart panel and login	Full order on your phone
10	Sun	Write an eval script for all 40 intents reporting success, violations, tool calls, latency and cost	Results table and failure log
11	Sun	Fix the failures, then re-run	Before and after numbers saved
12	Sun	Draft README.md (setup, test logins, feature status, AI usage log) and ARCHITECTURE.md (diagram, data model, trade-offs)	Submitted by 8 PM
A bonus feature such as voice comes only if step 11 is finished early.
After every step
1.  Run the test yourself. Do not trust “it works” from the AI.
2.  Ask: “Explain this like I will be interviewed on it. What could break?”
3.  Add one line to AI_USAGE.md: what the AI did, what you checked or changed.
4.  Commit and push.
If something fails, paste the exact error, what you expected and what happened. After two failed fixes, ask the tool to explain the cause before it edits again.
Before you press Submit
[ ] Live link works in an incognito window and will stay up until 31 January
[ ] No secrets in the repo or its history
[ ] Tool names and endpoints match the brief exactly
[ ] Your 3-line description says what it does, how it is built and what comes next
[ ] You understand the code. Links lock once you submit