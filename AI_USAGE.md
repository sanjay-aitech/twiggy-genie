# AI usage log

- Step 1: AI created the FastAPI database health endpoint, dependencies, environment example, Render configuration, and local setup instructions. The user should review and test the code before continuing.
- Step 2: AI created the SQLAlchemy tables and repeatable JSON dataset seeder, then tested reruns and dataset IDs with SQLite; PostgreSQL still needs verification against a reachable instance.
- Step 3: AI added password/token authentication, profile and eval-token APIs, allergen normalization, Supabase RLS setup, and cross-user tests; tests were run locally with SQLite.
- Step 4: AI added pure diet, allergen, opening-hours, and budget checks with structured errors and tests against real dataset records.
- Step 5: AI added guarded restaurant search and menu APIs with city, cuisine, diet, allergen, price, rating and ETA filters; tests verify R001 menu, safety restrictions, closed restaurants and travel ETA.
- Step 6: AI added the reusable cart/order service, authenticated cart and order APIs, five-minute single-use confirmations, order status simulation, and an additive database migration; tests cover ownership, guardrails, confirmation invalidation, high-value approval, cancellation limits, and status progression.
- Step 7: AI added the official MCP SDK Streamable HTTP endpoint with exactly eight typed tools, per-request bearer validation against existing tokens, shared catalog/commerce services, and host allowlisting; tests exercise missing/invalid tokens and a valid MCP tool call.
- Step 8: AI added the Gemini-backed LangGraph chat agent through the authenticated MCP adapter, SSE tool trace, per-user/chat in-memory checkpoints, code-owned preview approvals, and cart quantity/removal actions under the existing tool name; fake-model tests verify memory, restrictions, and both approval gates.
- Step 9: AI added a responsive browser client served by FastAPI for sign-up/login, profile preferences and location, streaming Genie chat with tool trace, cart preview with explicit approval, and live order-status polling; verified static routes and browser-script syntax locally.
- Approval fix: AI reproduced how `langchain-mcp-adapters` wraps MCP structured content in a `ToolMessage.artifact`, fixed extraction and explicit order-result reporting, and tested preview approval with real MCP `CallToolResult` conversion.
- Public UI routing fix: AI replaced the root-mounted MCP sub-app with an exact `/mcp` ASGI route, keeping the web page and static assets public; verified root/assets without a token and MCP 401 behavior.
