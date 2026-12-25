# twiggy-genie

## Run the API locally

1. Copy `.env.example` to `.env` and set `DATABASE_URL` to a reachable PostgreSQL database.
2. Install dependencies with `pip install -r requirements.txt`.
3. Start the server with `uvicorn app.main:app --reload`.
4. Open `http://127.0.0.1:8000/health`. It returns `{"status":"ok","database":"ok"}` when the database query succeeds.

The Render Blueprint is in `render.yaml`. Set `DATABASE_URL` in the Render service environment before deploying.

## Database schema and dataset

Create the tables with `python -m app.init_db`, then load or refresh the dataset with `python -m app.seed_data`. The seed script reads `data/restaurants.json` and `data/dishes.json`, preserves their IDs, and updates existing rows rather than adding duplicates when rerun.

Run the seed tests with `python -m unittest discover -s tests`.

## Accounts and profiles

- `POST /api/auth/signup` and `POST /api/auth/login` accept an email and password and return a bearer token.
- `GET /api/profile` and `PUT /api/profile` read or update the profile belonging to that token.
- `POST /api/eval/token` accepts `diet`, `allergens`, `city`, and optional `budget`, creates a fresh user, and returns a bearer token.

Passwords are stored as Argon2 hashes. Bearer tokens are random and only their SHA-256 hashes are stored. Allergen aliases are normalized to the dataset values; unknown allergens are rejected.

On PostgreSQL, `python -m app.init_db` enables row-level security on every application table without forcing it for the backend table owner. Apply `supabase/migrations/20261225131500_enable_rls.sql` in the Supabase SQL Editor as well; it enables RLS and removes table grants from Supabase's `anon` and `authenticated` roles. Do not add public RLS policies for these tables.

## Guardrails

`app.guardrails` contains side-effect-free checks for diets, allergens, restaurant opening hours, and budgets. Opening-hour checks require an explicit timezone-aware timestamp and evaluate it in Asia/Kolkata. `GuardrailViolation` exposes a machine-readable `code` and a user-facing message.

Run all tests with `python -m unittest discover -s tests -v`.