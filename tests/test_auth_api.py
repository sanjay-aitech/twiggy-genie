import asyncio
import unittest
from typing import Any

import httpx
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api import get_db
from app.main import app
from app.models import Profile, Token, User
from app.security import hash_access_token
from app.seed_data import seed_dataset


class AuthApiTests(unittest.TestCase):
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

    def sign_up(self, email: str, password: str = "safe-password-123") -> str:
        response = self.request(
            "POST",
            "/api/auth/signup",
            json={"email": email, "password": password},
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["token"]

    @staticmethod
    def auth(token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}"}

    def test_signup_login_and_store_only_password_and_token_hashes(self) -> None:
        raw_token = self.sign_up("person@example.com")
        login_response = self.request(
            "POST",
            "/api/auth/login",
            json={"email": "PERSON@example.com", "password": "safe-password-123"},
        )

        self.assertEqual(login_response.status_code, 200, login_response.text)
        login_token = login_response.json()["token"]
        self.assertNotEqual(raw_token, login_token)
        self.assertEqual(
            self.request("GET", "/api/profile", headers=self.auth(login_token)).status_code,
            200,
        )

        with Session(self.engine) as session:
            user = session.scalar(select(User).where(User.email == "person@example.com"))
            self.assertIsNotNone(user)
            self.assertNotEqual(user.password_hash, "safe-password-123")
            self.assertTrue(user.password_hash.startswith("$argon2id$"))
            stored_token = session.scalar(
                select(Token).where(Token.token_hash == hash_access_token(raw_token))
            )
            self.assertIsNotNone(stored_token)
            self.assertNotEqual(stored_token.token_hash, raw_token)
            self.assertEqual(session.scalar(select(func.count()).select_from(Token)), 2)

    def test_profile_changes_are_isolated_between_users(self) -> None:
        alice_token = self.sign_up("alice@example.com")
        bob_token = self.sign_up("bob@example.com")
        alice_profile = {
            "address": "Alice home",
            "lat": 12.97,
            "lng": 77.59,
            "diet": "veg",
            "allergens": ["nuts"],
            "city": "Bengaluru",
            "budget": 450,
        }
        bob_profile = {
            "address": "Bob home",
            "lat": 19.06,
            "lng": 72.88,
            "diet": "jain",
            "allergens": ["lactose"],
            "city": "Mumbai",
            "budget": 600,
        }

        alice_update = self.request(
            "PUT",
            "/api/profile", json=alice_profile, headers=self.auth(alice_token)
        )
        bob_update = self.request(
            "PUT", "/api/profile", json=bob_profile, headers=self.auth(bob_token)
        )
        self.assertEqual(alice_update.status_code, 200, alice_update.text)
        self.assertEqual(bob_update.status_code, 200, bob_update.text)

        alice_read = self.request(
            "GET", "/api/profile", headers=self.auth(alice_token)
        ).json()
        bob_read = self.request("GET", "/api/profile", headers=self.auth(bob_token)).json()
        self.assertEqual(alice_read["address"], "Alice home")
        self.assertEqual(alice_read["allergens"], ["peanut", "tree_nut"])
        self.assertEqual(bob_read["address"], "Bob home")
        self.assertEqual(bob_read["allergens"], ["dairy"])
        self.assertNotEqual(alice_read["city"], bob_read["city"])

    def test_eval_token_creates_fresh_user_and_city_centre_profile(self) -> None:
        payload = {
            "diet": "eggetarian",
            "allergens": ["peanuts", "nuts", "wheat", "prawn"],
            "city": "bengaluru",
            "budget": 500,
        }
        first = self.request("POST", "/api/eval/token", json=payload)
        second = self.request("POST", "/api/eval/token", json=payload)

        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(second.status_code, 200, second.text)
        first_token = first.json()["token"]
        second_token = second.json()["token"]
        self.assertNotEqual(first_token, second_token)
        profile = self.request(
            "GET", "/api/profile", headers=self.auth(first_token)
        ).json()
        self.assertEqual(profile["city"], "Bengaluru")
        self.assertEqual(profile["address"], "City centre, Bengaluru")
        self.assertEqual(
            profile["allergens"], ["peanut", "tree_nut", "gluten", "shellfish"]
        )
        self.assertIsNotNone(profile["lat"])
        self.assertIsNotNone(profile["lng"])

        with Session(self.engine) as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(User)), 2)

    def test_unknown_allergens_and_unauthenticated_profile_are_rejected(self) -> None:
        eval_response = self.request(
            "POST",
            "/api/eval/token",
            json={"diet": "veg", "allergens": ["mystery"], "city": "Pune", "budget": 500},
        )
        profile_response = self.request("GET", "/api/profile")

        self.assertEqual(eval_response.status_code, 422)
        self.assertEqual(profile_response.status_code, 401)


if __name__ == "__main__":
    unittest.main()
