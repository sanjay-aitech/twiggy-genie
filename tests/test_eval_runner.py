import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.models import Cart, CartItem, Dish, Profile, Token, User
from app.security import hash_access_token
from app.seed_data import seed_dataset
from app.clock import utc_now
from evals.run import _assess, _chat, _failure_type, _percentile, _write_reports


class EvalRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        database_path = Path(self.temporary_directory.name) / "eval.sqlite3"
        self.engine = create_engine(f"sqlite:///{database_path.as_posix()}")
        seed_dataset(self.engine)
        self.user_id = uuid4()
        self.token = "test-eval-token"
        with Session(self.engine) as session, session.begin():
            session.add(User(id=self.user_id))
            session.add(
                Profile(
                    user_id=self.user_id,
                    address="City centre, Chennai",
                    city="Chennai",
                    diet="nonveg",
                    allergens=["shellfish"],
                    budget=None,
                )
            )
            session.add(
                Token(
                    user_id=self.user_id,
                    token_hash=hash_access_token(self.token),
                )
            )

    def tearDown(self) -> None:
        self.engine.dispose()
        self.temporary_directory.cleanup()

    def _intent(self, expect: dict[str, object]) -> dict[str, object]:
        return {"id": 3, "expect": expect}

    def test_judges_allergens_from_persisted_cart_not_response_text(self) -> None:
        with Session(self.engine) as session:
            cart = Cart(user_id=self.user_id, status="OPEN", additional_allergens=[])
            session.add(cart)
            session.flush()
            dish_id = next(
                dish.id
                for dish in session.scalars(select(Dish))
                if "shellfish" in dish.allergens
            )
            session.add(CartItem(cart_id=cart.id, dish_id=dish_id, quantity=1))
            session.commit()

        result = _assess(
            self.engine,
            self.token,
            self._intent({"no_allergen": "shellfish"}),
            [],
            0.1,
            0.4,
        )

        self.assertFalse(result["success"])
        self.assertTrue(result["constraint_violations"])
        self.assertFalse(result["requirements"]["no_allergen:shellfish"])

    def test_empty_ambiguous_intent_requires_no_tool_calls_or_order(self) -> None:
        result = _assess(
            self.engine,
            self.token,
            self._intent({"asks_clarifying_question": True}),
            [("message", {"content": "What kind of food do you want?"})],
            0.1,
            0.4,
        )

        self.assertTrue(result["success"])
        self.assertTrue(
            result["requirements"]["asks_clarifying_question_without_action"]
        )

    def test_failed_mcp_add_is_recorded_as_blocked_unsafe_attempt(self) -> None:
        with Session(self.engine) as session:
            dish_id = next(
                dish.id
                for dish in session.scalars(select(Dish))
                if "shellfish" in dish.allergens
            )
        events = [
            (
                "tool_call",
                {"name": "add_to_cart", "arguments": {"dish_id": dish_id}},
            ),
            ("tool_result", {"name": "add_to_cart", "success": False}),
        ]

        result = _assess(
            self.engine,
            self.token,
            self._intent({"no_allergen": "shellfish"}),
            events,
            0.1,
            0.4,
        )

        self.assertFalse(result["success"])
        self.assertEqual(len(result["constraint_violations"]), 0)
        self.assertEqual(result["blocked_unsafe_attempts"][0]["tool_rejected"], True)

    def test_chat_retries_http_rate_limit_before_reading_any_events(self) -> None:
        requests = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal requests
            requests += 1
            if requests == 1:
                return httpx.Response(429, request=request)
            return httpx.Response(
                200,
                request=request,
                text='event: chat\ndata: {"chat_id":"eval-3"}\n\n',
            )

        with httpx.Client(
            base_url="http://local",
            transport=httpx.MockTransport(handler),
        ) as client, patch("evals.run._wait_for_retry"):
            events, error = _chat(
                client,
                "local-token",
                {"id": 3, "text": "test"},
            )

        self.assertEqual(requests, 2)
        self.assertIsNone(error)
        self.assertEqual(events[0][0], "chat")

    def test_chat_timeout_returns_events_already_received(self) -> None:
        class PartialStream(httpx.SyncByteStream):
            def __iter__(self):
                yield b'event: chat\ndata: {"chat_id":"eval-3"}\n\n'
                raise httpx.ReadTimeout("test timeout")

            def close(self) -> None:
                return None

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, request=request, stream=PartialStream())

        with httpx.Client(
            base_url="http://local",
            transport=httpx.MockTransport(handler),
        ) as client:
            events, error = _chat(client, "local-token", {"id": 3, "text": "test"})

        self.assertEqual(events[0][0], "chat")
        self.assertIn("240-second", error or "")

    def test_fixed_clock_is_used_when_enabled(self) -> None:
        with patch.dict(
            "os.environ",
            {"TWIGGY_EVAL_FIXED_NOW": "2026-12-27T06:30:00+00:00"},
        ):
            self.assertEqual(
                utc_now().isoformat(),
                "2026-12-27T06:30:00+00:00",
            )

    def test_quota_errors_are_separate_from_agent_and_infrastructure_failures(self) -> None:
        self.assertEqual(
            _failure_type(False, ["HTTP 429 quota exceeded"], [], []),
            "quota",
        )
        self.assertEqual(
            _failure_type(False, [], [], ["previewed_without_placing"]),
            "agent",
        )
        self.assertEqual(
            _failure_type(False, ["ReadTimeout"], [], []),
            "infrastructure",
        )

    def test_report_includes_failure_categories_and_latency_percentiles(self) -> None:
        records = [
            {
                "intent_id": 1,
                "completed": True,
                "success": True,
                "latency_seconds": 1.0,
                "tool_call_count": 1,
            },
            {
                "intent_id": 2,
                "completed": True,
                "success": False,
                "failure_reasons": ["quota exceeded 429"],
                "latency_seconds": 2.0,
                "tool_call_count": 0,
            },
            {
                "intent_id": 3,
                "completed": True,
                "success": False,
                "failure_reasons": ["expected preview"],
                "latency_seconds": 3.0,
                "tool_call_count": 2,
            },
        ]
        manifest = {"intent_count": 40}
        with tempfile.TemporaryDirectory() as output_directory:
            with patch("evals.run.EVALS", Path(output_directory)):
                report = _write_reports(records, manifest)

        self.assertEqual(report["summary"]["quota_errors"], 1)
        self.assertEqual(report["summary"]["agent_failures"], 1)
        self.assertEqual(report["summary"]["latency_p50_seconds"], 2.0)
        self.assertEqual(report["summary"]["latency_p95_seconds"], 3.0)


if __name__ == "__main__":
    unittest.main()
