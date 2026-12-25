import json
from pathlib import Path
from typing import Any

from sqlalchemy import insert, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.database import get_database_url, get_engine
from app.init_db import initialize_schema
from app.models import Dish, Restaurant

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIRECTORY = PROJECT_ROOT / "data"
EXPECTED_RESTAURANTS = 120
EXPECTED_DISHES = 3000
INSERT_BATCH_SIZE = 500


def _read_records(path: Path, expected_count: int) -> list[dict[str, Any]]:
    try:
        records = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"Unable to read valid JSON from {path}") from error

    if not isinstance(records, list):
        raise ValueError(f"{path} must contain a JSON array")
    if len(records) != expected_count:
        raise ValueError(f"{path} must contain {expected_count} records; found {len(records)}")
    if not all(isinstance(record, dict) for record in records):
        raise ValueError(f"Every record in {path} must be a JSON object")

    ids = [record.get("id") for record in records]
    if any(not isinstance(record_id, str) or not record_id for record_id in ids):
        raise ValueError(f"Every record in {path} must have a non-empty string id")
    if len(set(ids)) != len(ids):
        raise ValueError(f"Duplicate ids found in {path}")

    return records


def load_dataset(
    data_directory: Path = DATA_DIRECTORY,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    restaurants = _read_records(data_directory / "restaurants.json", EXPECTED_RESTAURANTS)
    dishes = _read_records(data_directory / "dishes.json", EXPECTED_DISHES)

    restaurant_ids = {restaurant["id"] for restaurant in restaurants}
    missing_restaurants = sorted(
        {dish.get("restaurant_id") for dish in dishes if dish.get("restaurant_id") not in restaurant_ids}
    )
    if missing_restaurants:
        raise ValueError(f"Dishes reference unknown restaurants: {', '.join(missing_restaurants)}")

    return restaurants, dishes


def _upsert_records(
    session: Session,
    model: type[Restaurant] | type[Dish],
    records: list[dict[str, Any]],
) -> None:
    record_ids = [record["id"] for record in records]
    primary_key = model.__table__.c.id
    existing_ids = set(session.scalars(select(primary_key).where(primary_key.in_(record_ids))))
    new_records = [record for record in records if record["id"] not in existing_ids]
    existing_records = [record for record in records if record["id"] in existing_ids]

    for offset in range(0, len(new_records), INSERT_BATCH_SIZE):
        session.execute(insert(model), new_records[offset : offset + INSERT_BATCH_SIZE])
    for offset in range(0, len(existing_records), INSERT_BATCH_SIZE):
        session.execute(update(model), existing_records[offset : offset + INSERT_BATCH_SIZE])


def seed_dataset(engine: Engine, data_directory: Path = DATA_DIRECTORY) -> tuple[int, int]:
    restaurants, dishes = load_dataset(data_directory)
    initialize_schema(engine)

    with Session(engine) as session, session.begin():
        _upsert_records(session, Restaurant, restaurants)
        _upsert_records(session, Dish, dishes)

    return len(restaurants), len(dishes)


def main() -> None:
    engine = get_engine(get_database_url())
    restaurant_count, dish_count = seed_dataset(engine)
    print(f"Seeded {restaurant_count} restaurants and {dish_count} dishes.")


if __name__ == "__main__":
    main()
