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