import asyncio
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import commerce
from app.api import get_db
from app.commerce import CommerceError
from app.main import app
from app.catalog import straight_line_distance_km, travel_minutes
from app.guardrails import check_allergens, check_diet, check_restaurant_open
from app.models import Dish, OrderEvent, Profile, Restaurant, Token
from app.security import hash_access_token
from app.seed_data import seed_dataset

NOW = datetime(2026, 12, 26, 6, 0, tzinfo=timezone.utc)


class CommerceTests(unittest.TestCase):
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
        self.token = self.eval_token()
        self.user_id = self.get_user_id(self.token)
        self.other_token = self.eval_token()
        self.other_user_id = self.get_user_id(self.other_token)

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

        with patch("app.commerce.datetime") as mocked_datetime:
            mocked_datetime.now.return_value = NOW
            return asyncio.run(send_request())

    def eval_token(self, diet: str = "veg", allergens: list[str] | None = None) -> str:
        response = self.request(
            "POST",
            "/api/eval/token",
            json={
                "diet": diet,
                "allergens": allergens or [],
                "city": "Bengaluru",
                "budget": 500,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["token"]

    def get_user_id(self, token: str):
        with Session(self.engine) as session:
            token_row = session.scalar(
                select(Token).where(Token.token_hash == hash_access_token(token))
            )
            self.assertIsNotNone(token_row)
            return token_row.user_id

    def test_cart_api_saves_chat_restrictions_and_returns_items(self) -> None:
        response = self.request(
            "POST",
            "/api/cart/items",
            headers={"Authorization": f"Bearer {self.token}"},
            json={
                "dish_id": "D0001",
                "quantity": 2,
                "allergens": ["soy"],
                "requested_budget": 900,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        cart = response.json()
        self.assertEqual(cart["total"], 686)
        self.assertEqual(cart["additional_allergens"], ["soy"])
        self.assertEqual(cart["requested_budget"], 900)
        self.assertEqual(cart["items"][0]["dish_id"], "D0001")

        viewed = self.request(
            "GET",
            "/api/cart",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(viewed.status_code, 200, viewed.text)
        self.assertEqual(viewed.json()["cart_id"], cart["cart_id"])

        preview = self.request(
            "POST",
            "/api/orders/preview",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.json()["address"], "City centre, Bengaluru")
        self.assertEqual(preview.json()["total"], 686)

        placed = self.request(
            "POST",
            "/api/orders",
            headers={"Authorization": f"Bearer {self.token}"},
            json={"confirmation_id": preview.json()["confirmation_id"]},
        )
        self.assertEqual(placed.status_code, 200, placed.text)
        self.assertEqual(placed.json()["status"], "PLACED")
        tracked = self.request(
            "GET",
            f"/api/orders/{placed.json()['order_id']}",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(tracked.status_code, 200, tracked.text)
        self.assertEqual(tracked.json()["status"], "PLACED")

    def test_add_rejects_profile_and_chat_allergens_and_hard_budget(self) -> None:
        egg_token = self.eval_token(diet="eggetarian", allergens=["egg"])
        egg_fried_rice = self._dish_named_in_city("Egg Fried Rice")
        blocked = self.request(
            "POST",
            "/api/cart/items",
            headers={"Authorization": f"Bearer {egg_token}"},
            json={"dish_id": egg_fried_rice},
        )
        self.assertEqual(blocked.status_code, 409)
        self.assertIn("ALLERGEN_BLOCKED", blocked.text)

        peanut_dish = self._dish_with_allergen("peanut")
        chat_blocked = self.request(
            "POST",
            "/api/cart/items",
            headers={"Authorization": f"Bearer {self.token}"},
            json={"dish_id": peanut_dish, "allergens": ["peanuts"]},
        )
        self.assertEqual(chat_blocked.status_code, 409)
        self.assertIn("ALLERGEN_BLOCKED", chat_blocked.text)

        too_expensive = self.request(
            "POST",
            "/api/cart/items",
            headers={"Authorization": f"Bearer {self.token}"},
            json={"dish_id": "D0001", "requested_budget": 100},
        )
        self.assertEqual(too_expensive.status_code, 409)
        self.assertIn("BUDGET_EXCEEDED", too_expensive.text)

    def test_cart_rejects_a_second_restaurant(self) -> None:
        with Session(self.engine) as session:
            commerce.add_to_cart(session, self.user_id, "D0001", now=NOW)
            second_dish = self._other_city_veg_dish(session)
            with self.assertRaises(CommerceError) as conflict:
                commerce.add_to_cart(session, self.user_id, second_dish, now=NOW)
            self.assertEqual(conflict.exception.code, "CART_RESTAURANT_CONFLICT")

    def test_chat_cart_edits_change_quantities_and_invalidate_previews(self) -> None:
        with Session(self.engine) as session:
            commerce.add_to_cart(
                session,
                self.user_id,
                "D0001",
                requested_budget=900,
                now=NOW,
            )
            preview = commerce.preview_order(session, self.user_id, now=NOW)

            updated = commerce.update_cart_item(
                session,
                self.user_id,
                "D0001",
                quantity=2,
                allergens=["soy"],
                requested_budget=850,
                now=NOW,
            )
            self.assertEqual(updated["items"][0]["quantity"], 2)
            self.assertEqual(updated["total"], 686)
            self.assertEqual(updated["additional_allergens"], ["soy"])
            self.assertEqual(updated["requested_budget"], 850)
            with self.assertRaises(CommerceError) as invalidated:
                commerce.place_order(
                    session,
                    self.user_id,
                    str(preview["confirmation_id"]),
                    now=NOW,
                )
            self.assertEqual(invalidated.exception.code, "CONFIRMATION_USED")

            removed = commerce.remove_from_cart(
                session,
                self.user_id,
                "D0001",
                allergens=["peanuts"],
                requested_budget=800,
                now=NOW,
            )
            self.assertEqual(removed["items"], [])
            self.assertEqual(removed["total"], 0)
            self.assertEqual(set(removed["additional_allergens"]), {"soy", "peanut"})
            self.assertEqual(removed["requested_budget"], 800)

    def test_chat_cart_quantity_update_respects_hard_budget_without_partial_change(self) -> None:
        with Session(self.engine) as session:
            commerce.add_to_cart(
                session,
                self.user_id,
                "D0001",
                requested_budget=400,
                now=NOW,
            )
            with self.assertRaises(CommerceError) as over_budget:
                commerce.update_cart_item(
                    session,
                    self.user_id,
                    "D0001",
                    quantity=2,
                    now=NOW,
                )
            self.assertEqual(over_budget.exception.code, "BUDGET_EXCEEDED")

            cart = commerce.view_cart(session, self.user_id, now=NOW)
            self.assertEqual(cart["items"][0]["quantity"], 1)
            self.assertEqual(cart["total"], 343)

    def test_removing_items_can_clear_cart_after_adding_a_restriction(self) -> None:
        with Session(self.engine) as session:
            dish_id = self._dish_with_allergen("peanut")
            commerce.add_to_cart(session, self.user_id, dish_id, now=NOW)

            removed = commerce.remove_from_cart(
                session,
                self.user_id,
                dish_id,
                allergens=["peanuts"],
                now=NOW,
            )

            self.assertEqual(removed["items"], [])
            self.assertIn("peanut", removed["additional_allergens"])

    def test_closed_restaurant_is_rejected_at_add_preview_and_place(self) -> None:
        with Session(self.engine) as session:
            closed_row = session.execute(
                select(Dish, Restaurant)
                .join(Restaurant, Dish.restaurant_id == Restaurant.id)
                .where(Restaurant.city == "Bengaluru", Restaurant.is_open.is_(False))
                .limit(1)
            ).one()
            closed_dish_id, closed_city = closed_row[0].id, closed_row[1].city
        closed_user_token = self.request(
            "POST",
            "/api/eval/token",
            json={
                "diet": "nonveg",
                "allergens": [],
                "city": closed_city,
                "budget": None,
            },
        ).json()["token"]
        closed_user = self.get_user_id(closed_user_token)
        with Session(self.engine) as session:
            closed_dish = session.get(Dish, closed_dish_id)
            with self.assertRaises(CommerceError) as add_error:
                commerce.add_to_cart(
                    session, closed_user, closed_dish.id, now=NOW
                )
            self.assertEqual(add_error.exception.code, "RESTAURANT_CLOSED")

            commerce.add_to_cart(session, self.user_id, "D0001", now=NOW)
            restaurant = session.get(Restaurant, "R001")
            restaurant.is_open = False
            with self.assertRaises(CommerceError) as preview_error:
                commerce.preview_order(session, self.user_id, now=NOW)
            self.assertEqual(preview_error.exception.code, "RESTAURANT_CLOSED")

            restaurant.is_open = True
            fresh_preview = commerce.preview_order(session, self.user_id, now=NOW)
            restaurant.is_open = False
            with self.assertRaises(CommerceError) as place_error:
                commerce.place_order(
                    session,
                    self.user_id,
                    str(fresh_preview["confirmation_id"]),
                    now=NOW,
                )
            self.assertEqual(place_error.exception.code, "RESTAURANT_CLOSED")

    def test_preview_confirmation_expires_is_single_use_and_dies_on_cart_change(self) -> None:
        with Session(self.engine) as session:
            commerce.add_to_cart(session, self.user_id, "D0001", now=NOW)
            preview = commerce.preview_order(session, self.user_id, now=NOW)
            self.assertEqual(preview["address"], "City centre, Bengaluru")
            self.assertEqual(preview["total"], 343)
            profile = session.get(Profile, self.user_id)
            restaurant = session.get(Restaurant, "R001")
            distance = straight_line_distance_km(
                profile.latitude, profile.longitude, restaurant.lat, restaurant.lng
            )
            self.assertEqual(
                preview["eta_minutes"],
                10 + travel_minutes(distance),
            )
            self.assertFalse(preview["requires_extra_confirmation"])
            self.assertEqual(
                preview["confirmation_expires_at"] - NOW,
                timedelta(minutes=5),
            )

            changed_preview = commerce.preview_order(session, self.user_id, now=NOW)
            commerce.add_to_cart(session, self.user_id, "D0001", now=NOW)
            with self.assertRaises(CommerceError) as changed:
                commerce.place_order(
                    session,
                    self.user_id,
                    str(changed_preview["confirmation_id"]),
                    now=NOW,
                )
            self.assertEqual(changed.exception.code, "CONFIRMATION_USED")

            current_preview = commerce.preview_order(session, self.user_id, now=NOW)
            order = commerce.place_order(
                session,
                self.user_id,
                str(current_preview["confirmation_id"]),
                now=NOW,
            )
            with self.assertRaises(CommerceError) as reused:
                commerce.place_order(
                    session,
                    self.user_id,
                    str(current_preview["confirmation_id"]),
                    now=NOW,
                )
            self.assertEqual(reused.exception.code, "CONFIRMATION_USED")
            self.assertEqual(order["status"], "PLACED")

        with Session(self.engine) as session:
            commerce.add_to_cart(session, self.user_id, "D0001", now=NOW)
            expiring = commerce.preview_order(session, self.user_id, now=NOW)
            with self.assertRaises(CommerceError) as expired:
                commerce.place_order(
                    session,
                    self.user_id,
                    str(expiring["confirmation_id"]),
                    now=NOW + timedelta(minutes=5, seconds=1),
                )
            self.assertEqual(expired.exception.code, "CONFIRMATION_EXPIRED")

    def test_high_total_requires_second_approval_and_orders_are_private(self) -> None:
        with Session(self.engine) as session:
            commerce.add_to_cart(session, self.user_id, "D0001", quantity=6, now=NOW)
            preview = commerce.preview_order(session, self.user_id, now=NOW)
            self.assertEqual(preview["total"], 2058)
            self.assertTrue(preview["requires_extra_confirmation"])
            with self.assertRaises(CommerceError) as missing_second_yes:
                commerce.place_order(
                    session,
                    self.user_id,
                    str(preview["confirmation_id"]),
                    now=NOW,
                )
            self.assertEqual(missing_second_yes.exception.code, "EXTRA_CONFIRMATION_REQUIRED")

            approved_preview = commerce.preview_order(session, self.user_id, now=NOW)
            order = commerce.place_order(
                session,
                self.user_id,
                str(approved_preview["confirmation_id"]),
                extra_approved=True,
                now=NOW,
            )
            self.assertEqual(order["total"], 2058)

            with self.assertRaises(CommerceError) as private_order:
                commerce.track_order(session, self.other_user_id, str(order["order_id"]))
            self.assertEqual(private_order.exception.status_code, 404)
            self.assertEqual(
                commerce.view_cart(session, self.other_user_id, now=NOW)["items"],
                [],
            )

    def test_order_status_tracks_elapsed_time_and_cancel_boundary(self) -> None:
        with Session(self.engine) as session:
            commerce.add_to_cart(session, self.user_id, "D0001", now=NOW)
            preview = commerce.preview_order(session, self.user_id, now=NOW)
            order = commerce.place_order(
                session, self.user_id, str(preview["confirmation_id"]), now=NOW
            )
            cancelled = commerce.cancel_order(
                session, self.user_id, str(order["order_id"]), now=NOW
            )
            self.assertEqual(cancelled["status"], "CANCELLED")

            unchanged = commerce.track_order(
                session,
                self.user_id,
                str(order["order_id"]),
                now=NOW + timedelta(minutes=10),
            )
            self.assertEqual(unchanged["status"], "CANCELLED")

            commerce.add_to_cart(session, self.other_user_id, "D0001", now=NOW)
            second_preview = commerce.preview_order(session, self.other_user_id, now=NOW)
            second_order = commerce.place_order(
                session,
                self.other_user_id,
                str(second_preview["confirmation_id"]),
                now=NOW,
            )

        order_id = str(second_order["order_id"])
        thresholds = (
            (0, "PLACED"),
            (29, "PLACED"),
            (30, "ACCEPTED"),
            (59, "ACCEPTED"),
            (60, "PREPARING"),
            (119, "PREPARING"),
        )
        for seconds, expected in thresholds:
            with Session(self.engine) as session:
                updated = commerce.track_order(
                    session,
                    self.other_user_id,
                    order_id,
                    now=NOW + timedelta(seconds=seconds),
                )
                self.assertEqual(updated["status"], expected)

        with Session(self.engine) as session:
            with self.assertRaises(CommerceError) as too_late:
                commerce.cancel_order(
                    session,
                    self.other_user_id,
                    order_id,
                    now=NOW + timedelta(seconds=120),
                )
            self.assertEqual(too_late.exception.code, "ORDER_NOT_CANCELLABLE")
            at_boundary = commerce.track_order(
                session,
                self.other_user_id,
                order_id,
                now=NOW + timedelta(seconds=120),
            )
            self.assertEqual(at_boundary["status"], "OUT_FOR_DELIVERY")

        for seconds, expected in (
            (120, "OUT_FOR_DELIVERY"),
            (179, "OUT_FOR_DELIVERY"),
            (180, "DELIVERED"),
        ):
            with Session(self.engine) as session:
                updated = commerce.track_order(
                    session,
                    self.other_user_id,
                    order_id,
                    now=NOW + timedelta(seconds=seconds),
                )
                self.assertEqual(updated["status"], expected)

        with Session(self.engine) as session:
            order_events = list(
                session.scalars(
                    select(OrderEvent)
                    .where(OrderEvent.order_id == uuid.UUID(order_id))
                    .order_by(OrderEvent.id)
                )
            )
            self.assertEqual(
                [event.status for event in order_events],
                ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"],
            )
            self.assertEqual(
                [
                    (
                        event.created_at.replace(tzinfo=timezone.utc)
                        if event.created_at.tzinfo is None
                        else event.created_at.astimezone(timezone.utc)
                    )
                    for event in order_events
                ],
                [
                    NOW,
                    NOW + timedelta(seconds=30),
                    NOW + timedelta(seconds=60),
                    NOW + timedelta(seconds=120),
                    NOW + timedelta(seconds=180),
                ],
            )

            earlier_read = commerce.track_order(
                session,
                self.other_user_id,
                order_id,
                now=NOW + timedelta(seconds=90),
            )
            self.assertEqual(earlier_read["status"], "DELIVERED")

    def _dishes(self) -> list[Dish]:
        with Session(self.engine) as session:
            return list(session.scalars(select(Dish)).all())

    def _dish_with_allergen(self, allergen: str) -> str:
        with Session(self.engine) as session:
            matching = session.execute(
                select(Dish, Restaurant)
                .join(Restaurant, Dish.restaurant_id == Restaurant.id)
                .where(
                    Restaurant.city == "Bengaluru",
                    Dish.veg_type == "veg",
                )
            ).all()
            for dish, restaurant in matching:
                if allergen not in (dish.allergens or []):
                    continue
                try:
                    check_diet(dish.id, "veg", dish.veg_type, dish.jain_friendly)
                    check_restaurant_open(
                        restaurant.is_open, restaurant.open_hours, NOW
                    )
                except ValueError:
                    continue
                return dish.id
            self.fail(f"No open Bengaluru veg dish contains {allergen}")

    def _dish_named_in_city(self, name: str) -> str:
        with Session(self.engine) as session:
            matches = session.execute(
                select(Dish, Restaurant)
                .join(Restaurant, Dish.restaurant_id == Restaurant.id)
                .where(
                    Restaurant.city == "Bengaluru",
                    Dish.name == name,
                )
            ).all()
            for dish, restaurant in matches:
                try:
                    check_restaurant_open(
                        restaurant.is_open, restaurant.open_hours, NOW
                    )
                except ValueError:
                    continue
                return dish.id
            self.fail(f"No open Bengaluru restaurant serves {name}")

    def _other_city_veg_dish(self, session: Session) -> str:
        candidates = session.execute(
            select(Dish, Restaurant)
            .join(Restaurant, Dish.restaurant_id == Restaurant.id)
            .where(
                Restaurant.city == "Bengaluru",
                Restaurant.id != "R001",
                Dish.veg_type == "veg",
            )
            .order_by(Dish.id)
        ).all()
        for dish, restaurant in candidates:
            try:
                check_diet(dish.id, "veg", dish.veg_type, dish.jain_friendly)
                check_allergens(dish.id, dish.allergens, [], dish.veg_type)
                check_restaurant_open(restaurant.is_open, restaurant.open_hours, NOW)
            except ValueError:
                continue
            return dish.id
        self.fail("No eligible second restaurant dish found for the conflict test")

    def test_migration_only_adds_columns_without_destructive_sql(self) -> None:
        migration = (
            Path(__file__).resolve().parents[1]
            / "supabase"
            / "migrations"
            / "20261226110000_add_cart_restrictions_and_order_snapshots.sql"
        ).read_text(encoding="utf-8").casefold()
        self.assertEqual(migration.count("add column if not exists"), 4)
        self.assertNotIn("drop table", migration)
        self.assertNotIn("truncate", migration)
        self.assertNotIn("delete from", migration)


if __name__ == "__main__":
    unittest.main()
