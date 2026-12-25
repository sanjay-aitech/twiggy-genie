# twiggy-genie

## Run the API locally

1. Copy `.env.example` to `.env` and set `DATABASE_URL` to a reachable PostgreSQL database.
2. Install dependencies with `pip install -r requirements.txt`.
3. Start the server with `uvicorn app.main:app --reload`.
4. Open `http://127.0.0.1:8000/health`. It returns `{"status":"ok","database":"ok"}` when the database query succeeds.

The Render Blueprint is in `render.yaml`. Set `DATABASE_URL` in the Render service environment before deploying.