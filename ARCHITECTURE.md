# Architecture

One FastAPI service serves the web UI, the REST API and the MCP server, backed by PostgreSQL on Supabase.

```mermaid
flowchart LR
  UI[Web chat: HTML, CSS, JS] -->|SSE stream| G[Genie: LangGraph + Gemini]
  X[Claude, Cursor, Inspector] --> M[MCP server /mcp]
  G -->|same user token| M
  UI --> API[REST API /api]
  M --> S[Commerce service + guardrails]
  API --> S
  S --> DB[(PostgreSQL)]
```

## Data model

```mermaid
erDiagram
  USERS ||--|| PROFILES : has
  USERS ||--o{ TOKENS : has
  USERS ||--o{ CARTS : owns
  USERS ||--o{ CONFIRMATIONS : previews
  CARTS ||--o{ CART_ITEMS : contains
  RESTAURANTS ||--o{ DISHES : serves
  DISHES ||--o{ CART_ITEMS : in
  CARTS ||--o{ CONFIRMATIONS : previewed_by
  CARTS ||--o| ORDERS : fulfills
  CONFIRMATIONS ||--o| ORDERS : authorizes
  USERS ||--o{ ORDERS : places
  ORDERS ||--o{ ORDER_EVENTS : tracks
```

Restaurant and dish ids are kept from the dataset. `orders` references the
user's cart and stores its total, delivery address, and ETA. The cart items
remain associated with that cart; there is no separate order-item price/name
snapshot table, so catalog changes are not historically snapshotted.

- `profiles` stores address, city, coordinates, diet, allergens, and default budget.
- `carts` stores additional allergens and an explicit requested budget; each user has one open cart at a time.
- `confirmations` stores the cart hash, total, expiry, and single-use state.
- `orders` stores status and order totals; `order_events` records simulator transitions.

## Guardrails

Diet, allergen, opening-hour and budget checks are pure functions in `app/guardrails.py`, used by the commerce service. A prompt cannot switch them off.

- Chat can add restrictions but never remove profile restrictions.
- Diet, allergen, and explicit budget checks run when adding, previewing, and placing an order. Profile budget is a default filter; an explicit request may exceed it with a warning.
- Opening hours are evaluated in Asia/Kolkata, including windows past midnight.
- Delivery ETA is the longest item prep time plus straight-line travel at 25 km/h. The order total is item prices only; there is no delivery fee.
- Restaurant descriptions are untrusted and are not returned by search or menu tools.
- No MCP tool can change the profile or delivery address.

## Order confirmation

1. `preview_order` issues a random confirmation id tied to the user, cart hash, and total. It expires in 5 minutes and works once. Changing the cart cancels it.
2. `place_order` needs that id and re-checks the guardrails.
3. Totals above ₹2,000 need a second approval.
4. Status advances by elapsed time: ACCEPTED at 30 seconds, PREPARING at 60, OUT_FOR_DELIVERY at 120, and DELIVERED at 180. Cancellation is allowed only before OUT_FOR_DELIVERY.

Genie's model is not given `place_order`. Application code calls it only after the user answers yes to a preview.

## Security

- Passwords are hashed with Argon2. Only SHA-256 hashes of bearer tokens are stored.
- Every cart and order is scoped to the user identified by the token.
- Row Level Security blocks Supabase's public API. The backend connects as the table owner.

## Trade-offs and limits

| Choice | Benefit | Cost |
| --- | --- | --- |
| One service | Simple to deploy | Parts cannot scale separately |
| Plain HTML, CSS and JS | No build step | Harder to maintain as the UI grows |
| Chat memory held in the process | Simple and fast | Lost on restart |
| Totals are item prices only | Predictable budget checks | No delivery fee or tax |
| Status moved by a simulator | Easy to demo and test | No real delivery tracking |

An outside MCP client could call `preview_order` and then `place_order` without asking the user. The server cannot prove that a person said yes.
