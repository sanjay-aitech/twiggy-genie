import asyncio
import unittest
from typing import Any

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api import get_db
from app.main import app
from app.seed_data import seed_dataset


class CatalogApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        seed_dataset(self.engine)

        def override_get_db():
            with Session(self.engine) as session:
                yield session

        app.dependency_overrides[get_db] = override_get_db

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        self.engine.dispose()

    def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        async def send_request() -> httpx.Response:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                return await client.request(method, url, **kwargs)

        return asyncio.run(send_request())

    def eval_token(
        self,
        city: str = "Bengaluru",
        diet: str = "veg",
        allergens: list[str] | None = None,
        budget: int | None = None,
    ) -> str:
        response = self.request(
            "POST",
            "/api/eval/token",
            json={
                "diet": diet,
                "allergens": allergens or [],
                "city": city,
                "budget": budget,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["token"]

    @staticmethod
    def auth(token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}"}

    def test_r001_menu_loads_and_does_not_expose_description(self) -> None:
        token = self.eval_token()
        response = self.request(
            "GET",
            "/api/restaurants/R001/menu",
            headers=self.auth(token),
        )
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["restaurant_id"], "R001")
        self.assertNotIn("description", payload)
        dish_ids = {dish["id"] for dish in payload["dishes"]}
        self.assertIn("D0001", dish_ids)
        self.assertNotIn("D0002", dish_ids)
        self.assertTrue(payload["can_order"])
        self.assertGreater(payload["distance_km"], 0)
        self.assertTrue(all(dish["eta_minutes"] > dish["prep_minutes"] for dish in payload["dishes"]))

    def test_search_filters_cuisine_price_rating_diet_allergens_and_eta(self) -> None:
        token = self.eval_token(diet="veg", allergens=["peanuts"], budget=500)
        response = self.request(
            "GET",
            "/api/restaurants/search",
            params={
                "cuisine": "South Indian",
                "veg": "true",
                "max_price": 400,
                "min_rating": 4,
                "max_eta": 60,
            },
            headers=self.auth(token),
        )
        self.assertEqual(response.status_code, 200, response.text)
        results = response.json()
        self.assertTrue(results)
        for restaurant in results:
            self.assertEqual(restaurant["cuisine"], "South Indian")
            self.assertGreaterEqual(restaurant["rating"], 4)
            self.assertLessEqual(restaurant["eta_minutes"], 60)
            self.assertTrue(restaurant["can_order"])
            self.assertNotIn("description", restaurant)

        menu = self.request(
            "GET",
            "/api/restaurants/R001/menu",
            headers=self.auth(token),
        ).json()
        for dish in menu["dishes"]:
            self.assertEqual(dish["veg_type"], "veg")
            self.assertLessEqual(dish["price"], 500)
            self.assertNotIn("peanut", dish["allergens"])

    def test_request_restrictions_do_not_remove_profile_restrictions(self) -> None:
        token = self.eval_token(diet="jain", allergens=["egg"])
        menu = self.request(
            "GET",
            "/api/restaurants/R001/menu",
            params={"diet": "nonveg"},
            headers=self.auth(token),
        )
        self.assertEqual(menu.status_code, 200, menu.text)
        for dish in menu.json()["dishes"]:
            self.assertEqual(dish["veg_type"], "veg")
            self.assertTrue(dish["jain_friendly"])

    def test_closed_restaurants_are_marked_and_menu_cannot_be_ordered(self) -> None:
        token = self.eval_token(city="Bengaluru")
        search = self.request(
            "GET",
            "/api/restaurants/search",
            headers=self.auth(token),
        )
        self.assertEqual(search.status_code, 200, search.text)
        closed = [item for item in search.json() if not item["can_order"]]
        self.assertTrue(closed)

        closed_id = closed[0]["id"]
        menu = self.request(
            "GET",
            f"/api/restaurants/{closed_id}/menu",
            headers=self.auth(token),
        )
        self.assertEqual(menu.status_code, 200, menu.text)
        self.assertFalse(menu.json()["can_order"])
        self.assertFalse(menu.json()["is_open"])

    def test_city_isolation_and_unknown_restaurant(self) -> None:
        token = self.eval_token(city="Mumbai")
        wrong_city = self.request(
            "GET",
            "/api/restaurants/R001/menu",
            headers=self.auth(token),
        )
        missing = self.request(
            "GET",
            "/api/restaurants/R999/menu",
            headers=self.auth(token),
        )
        self.assertEqual(wrong_city.status_code, 403)
        self.assertEqual(missing.status_code, 404)


if __name__ == "__main__":
    unittest.main()
