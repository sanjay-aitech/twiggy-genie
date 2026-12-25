import unittest

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.models import Base, Dish, Restaurant
from app.seed_data import EXPECTED_DISHES, EXPECTED_RESTAURANTS, load_dataset, seed_dataset


class SeedDataTests(unittest.TestCase):
    def test_all_required_tables_are_defined(self) -> None:
        self.assertEqual(
            set(Base.metadata.tables),
            {
                "users",
                "profiles",
                "tokens",
                "restaurants",
                "dishes",
                "carts",
                "cart_items",
                "confirmations",
                "orders",
                "order_events",
            },
        )

    def test_seed_is_repeatable_and_keeps_dataset_ids(self) -> None:
        engine = create_engine("sqlite:///:memory:")
        try:
            first_counts = seed_dataset(engine)
            second_counts = seed_dataset(engine)

            self.assertEqual(first_counts, (EXPECTED_RESTAURANTS, EXPECTED_DISHES))
            self.assertEqual(second_counts, first_counts)
            with Session(engine) as session:
                self.assertEqual(session.scalar(select(func.count()).select_from(Restaurant)), 120)
                self.assertEqual(session.scalar(select(func.count()).select_from(Dish)), 3000)
                self.assertIsNotNone(session.get(Restaurant, "R001"))
                self.assertIsNotNone(session.get(Dish, "D0001"))
        finally:
            engine.dispose()

    def test_dataset_references_existing_restaurants(self) -> None:
        restaurants, dishes = load_dataset()
        restaurant_ids = {restaurant["id"] for restaurant in restaurants}

        self.assertEqual(len(restaurant_ids), EXPECTED_RESTAURANTS)
        self.assertTrue(all(dish["restaurant_id"] in restaurant_ids for dish in dishes))


if __name__ == "__main__":
    unittest.main()
