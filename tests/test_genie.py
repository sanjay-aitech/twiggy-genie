import asyncio
import unittest
from typing import Any
from unittest.mock import patch
from uuid import uuid4

import httpx
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import StructuredTool
from langchain_mcp_adapters.tools import _convert_call_tool_result
from mcp.types import CallToolResult, TextContent
from pydantic import BaseModel
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import genie as genie_module
from app.api import get_db
from app.main import app
from app.seed_data import seed_dataset


class EmptyArgs(BaseModel):
    pass


class AddCartArgs(BaseModel):
    dish_id: str
    action: str = "add"
    quantity: int | None = None
    allergens: list[str] | None = None
    requested_budget: int | None = None


class PlaceOrderArgs(BaseModel):
    confirmation_id: str
    extra_approved: bool = False


class FakeToolModel(FakeMessagesListChatModel):
    def bind_tools(self, tools: Any, **kwargs: Any) -> "FakeToolModel":
        del kwargs
        object.__setattr__(
            self,
            "bound_tool_names",
            [tool.name for tool in tools],
        )
        return self

    def _generate(
        self,
        messages: Any,
        stop: Any = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> Any:
        calls = getattr(self, "seen_messages", [])
        calls.append(messages)
        object.__setattr__(self, "seen_messages", calls)
        return super()._generate(
            messages,
            stop=stop,
            run_manager=run_manager,
            **kwargs,
        )


class FakeMcpClient:
    def __init__(self, tools: list[StructuredTool]) -> None:
        self.tools = tools

    async def get_tools(self) -> list[StructuredTool]:
        return self.tools


def fake_tools(
    calls: list[dict[str, Any]],
    total: int = 2300,
) -> list[StructuredTool]:
    async def add_to_cart(
        dish_id: str,
        action: str = "add",
        quantity: int | None = None,
        allergens: list[str] | None = None,
        requested_budget: int | None = None,
    ) -> dict[str, Any]:
        calls.append(
            {
                "tool": "add_to_cart",
                "dish_id": dish_id,
                "action": action,
                "quantity": quantity,
                "allergens": allergens,
                "requested_budget": requested_budget,
            }
        )
        return {"items": [{"dish_id": dish_id, "quantity": quantity or 1}]}

    async def preview_order() -> dict[str, Any]:
        calls.append({"tool": "preview_order"})
        return {
            "confirmation_id": "confirm-123",
            "total": total,
            "requires_extra_confirmation": total > 2000,
            "items": [{"name": "Dosa", "quantity": 1}],
            "address": "Home",
            "eta_minutes": 20,
        }

    async def place_order(
        confirmation_id: str,
        extra_approved: bool = False,
    ) -> dict[str, Any]:
        calls.append(
            {
                "tool": "place_order",
                "confirmation_id": confirmation_id,
                "extra_approved": extra_approved,
            }
        )
        return {"order_id": "order-123", "status": "PLACED"}

    return [
        StructuredTool(
            name="add_to_cart",
            description="Add, set quantity, or remove a cart item.",
            args_schema=AddCartArgs,
            coroutine=add_to_cart,
        ),
        StructuredTool(
            name="preview_order",
            description="Preview the authenticated user's cart.",
            args_schema=EmptyArgs,
            coroutine=preview_order,
        ),
        StructuredTool(
            name="place_order",
            description="Place a confirmed order.",
            args_schema=PlaceOrderArgs,
            coroutine=place_order,
        ),
    ]


def tool_call(name: str, args: dict[str, Any], call_id: str) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"name": name, "args": args, "id": call_id, "type": "tool_call"}],
    )


async def collect(stream: Any) -> str:
    return "".join([chunk async for chunk in stream])


class GenieAgentTests(unittest.TestCase):
    def make_agent(
        self,
        model: FakeToolModel,
        calls: list[dict[str, Any]],
        total: int = 2300,
    ) -> genie_module.GenieAgent:
        tools = fake_tools(calls, total)

        def create_client(token: str, interceptors: list[Any]) -> FakeMcpClient:
            self.assertTrue(token)
            self.assertEqual(len(interceptors), 1)
            return FakeMcpClient(tools)

        return genie_module.GenieAgent(
            client_factory=create_client,
            model_factory=lambda: model,
        )

    def test_preview_requires_user_yes_then_a_second_yes_above_two_thousand(self) -> None:
        async def run_test() -> None:
            calls: list[dict[str, Any]] = []
            model = FakeToolModel(
                responses=[
                    tool_call("preview_order", {}, "preview-call"),
                    AIMessage(content="Review this preview and reply yes to continue."),
                ]
            )
            agent = self.make_agent(model, calls)
            user_id = uuid4()
            chat_id = "chat-one"

            preview_events = await collect(
                agent.stream(user_id, chat_id, "Order a dosa", "user-token")
            )
            self.assertIn("event: preview", preview_events)
            self.assertIn("confirm-123", preview_events)
            self.assertNotIn("place_order", model.bound_tool_names)
            self.assertEqual([call["tool"] for call in calls], ["preview_order"])

            first_yes = await collect(
                agent.stream(user_id, chat_id, "yes", "user-token")
            )
            self.assertIn("event: approval_required", first_yes)
            self.assertNotIn("event: order_placed", first_yes)
            self.assertEqual(len(calls), 1)

            second_yes = await collect(
                agent.stream(user_id, chat_id, "yes", "user-token")
            )
            self.assertIn("event: order_placed", second_yes)
            self.assertEqual(
                calls[-1],
                {
                    "tool": "place_order",
                    "confirmation_id": "confirm-123",
                    "extra_approved": True,
                },
            )

        asyncio.run(run_test())

    def test_regular_order_places_after_one_yes(self) -> None:
        async def run_test() -> None:
            calls: list[dict[str, Any]] = []
            model = FakeToolModel(
                responses=[
                    tool_call("preview_order", {}, "preview-call"),
                    AIMessage(content="Review this preview and reply yes."),
                ]
            )
            agent = self.make_agent(model, calls, total=500)
            user_id = uuid4()

            await collect(agent.stream(user_id, "regular-order", "Order dosa", "token"))
            confirmation = await collect(
                agent.stream(user_id, "regular-order", "yes", "token")
            )

            self.assertIn("event: order_placed", confirmation)
            self.assertEqual(
                calls[-1],
                {
                    "tool": "place_order",
                    "confirmation_id": "confirm-123",
                    "extra_approved": False,
                },
            )

        asyncio.run(run_test())

    def test_real_mcp_preview_artifact_is_saved_and_yes_places_order(self) -> None:
        async def run_test() -> None:
            calls: list[dict[str, Any]] = []
            total = 500
            model = FakeToolModel(
                responses=[
                    tool_call("preview_order", {}, "preview-call"),
                    AIMessage(content="Review this preview and reply yes."),
                ]
            )
            tools = fake_tools(calls, total)

            async def real_format_preview() -> tuple[Any, Any]:
                calls.append({"tool": "preview_order"})
                result = CallToolResult(
                    content=[
                        TextContent(type="text", text="Preview generated.")
                    ],
                    structuredContent={
                        "result": {
                            "confirmation_id": "real-mcp-confirmation",
                            "total": total,
                            "requires_extra_confirmation": False,
                            "items": [{"name": "Dosa", "quantity": 1}],
                            "address": "Home",
                            "eta_minutes": 20,
                        }
                    },
                    isError=False,
                )
                return _convert_call_tool_result(result)

            async def real_format_place_order(
                confirmation_id: str,
                extra_approved: bool = False,
            ) -> tuple[Any, Any]:
                calls.append(
                    {
                        "tool": "place_order",
                        "confirmation_id": confirmation_id,
                        "extra_approved": extra_approved,
                    }
                )
                result = CallToolResult(
                    content=[TextContent(type="text", text="Order placed.")],
                    structuredContent={
                        "result": {
                            "order_id": "real-mcp-order",
                            "status": "PLACED",
                        }
                    },
                    isError=False,
                )
                return _convert_call_tool_result(result)

            tools[1] = StructuredTool(
                name="preview_order",
                description="Preview the authenticated user's cart.",
                args_schema=EmptyArgs,
                coroutine=real_format_preview,
                response_format="content_and_artifact",
            )
            tools[2] = StructuredTool(
                name="place_order",
                description="Place a confirmed order.",
                args_schema=PlaceOrderArgs,
                coroutine=real_format_place_order,
                response_format="content_and_artifact",
            )

            def create_client(token: str, interceptors: list[Any]) -> FakeMcpClient:
                self.assertEqual(token, "user-token")
                self.assertEqual(len(interceptors), 1)
                return FakeMcpClient(tools)

            agent = genie_module.GenieAgent(
                client_factory=create_client,
                model_factory=lambda: model,
            )
            user_id = uuid4()
            chat_id = "real-mcp-chat"
            preview_events = await collect(
                agent.stream(user_id, chat_id, "Order a dosa", "user-token")
            )

            self.assertIn("event: preview", preview_events)
            pending = agent.pending[(user_id, chat_id)]
            self.assertEqual(
                pending.confirmation_id,
                "real-mcp-confirmation",
            )
            self.assertNotIn("place_order", model.bound_tool_names)
            self.assertEqual([call["tool"] for call in calls], ["preview_order"])

            confirmation = await collect(
                agent.stream(user_id, chat_id, "yes", "user-token")
            )
            self.assertIn("event: order_placed", confirmation)
            self.assertIn("Order ID: real-mcp-order", confirmation)
            self.assertIn("Status: PLACED", confirmation)
            self.assertEqual(
                calls[-1],
                {
                    "tool": "place_order",
                    "confirmation_id": "real-mcp-confirmation",
                    "extra_approved": False,
                },
            )

        asyncio.run(run_test())

    def test_unverifiable_order_result_returns_clear_error(self) -> None:
        async def run_test() -> None:
            calls: list[dict[str, Any]] = []
            model = FakeToolModel(
                responses=[
                    tool_call("preview_order", {}, "preview-call"),
                    AIMessage(content="Review this preview and reply yes."),
                ]
            )
            tools = fake_tools(calls, total=500)

            async def invalid_place_order(
                confirmation_id: str,
                extra_approved: bool = False,
            ) -> dict[str, Any]:
                calls.append(
                    {
                        "tool": "place_order",
                        "confirmation_id": confirmation_id,
                        "extra_approved": extra_approved,
                    }
                )
                return {"message": "Unexpected response"}

            tools[2] = StructuredTool(
                name="place_order",
                description="Place a confirmed order.",
                args_schema=PlaceOrderArgs,
                coroutine=invalid_place_order,
            )

            def create_client(token: str, interceptors: list[Any]) -> FakeMcpClient:
                return FakeMcpClient(tools)

            agent = genie_module.GenieAgent(
                client_factory=create_client,
                model_factory=lambda: model,
            )
            user_id = uuid4()
            chat_id = "invalid-order-response"
            await collect(agent.stream(user_id, chat_id, "Order a dosa", "user-token"))
            result = await collect(agent.stream(user_id, chat_id, "yes", "user-token"))

            self.assertIn("event: error", result)
            self.assertIn("order response could not be verified", result)
            self.assertNotIn("event: order_placed", result)
            self.assertEqual(calls[-1]["tool"], "place_order")

        asyncio.run(run_test())

    def test_agent_remembers_cart_items_for_follow_up_quantity_edits(self) -> None:
        async def run_test() -> None:
            calls: list[dict[str, Any]] = []
            model = FakeToolModel(
                responses=[
                    tool_call(
                        "add_to_cart",
                        {"dish_id": "D0001", "action": "add", "quantity": 1},
                        "add-call",
                    ),
                    AIMessage(content="Added one dosa."),
                    tool_call(
                        "add_to_cart",
                        {
                            "dish_id": "D0001",
                            "action": "set_quantity",
                            "quantity": 2,
                        },
                        "update-call",
                    ),
                    AIMessage(content="Updated the dosa quantity to two."),
                ]
            )
            agent = self.make_agent(model, calls)
            user_id = uuid4()

            await collect(agent.stream(user_id, "thread-a", "Add a dosa", "token"))
            follow_up = await collect(
                agent.stream(user_id, "thread-a", "Make it two", "token")
            )

            self.assertIn("Updated the dosa quantity to two.", follow_up)
            self.assertEqual(
                [(call["action"], call["quantity"]) for call in calls],
                [("add", 1), ("set_quantity", 2)],
            )
            self.assertTrue(
                any(
                    isinstance(message, HumanMessage)
                    and message.content == "Add a dosa"
                    for message in model.seen_messages[-1]
                )
            )

        asyncio.run(run_test())

    def test_chat_restrictions_are_added_to_tools_and_never_removed(self) -> None:
        async def run_test() -> None:
            restrictions = genie_module._ChatRestrictions(["peanut"], 300)
            captured: dict[str, Any] = {}

            async def handler(request: Any) -> Any:
                captured.update(request.args)
                return {"ok": True}

            from langchain_mcp_adapters.interceptors import MCPToolCallRequest

            await restrictions(
                MCPToolCallRequest(
                    name="add_to_cart",
                    args={"dish_id": "D0001", "allergens": [], "requested_budget": 500},
                    server_name="twiggy",
                ),
                handler,
            )
            self.assertEqual(captured["allergens"], ["peanut"])
            self.assertEqual(captured["requested_budget"], 300)

            captured.clear()
            await restrictions(
                MCPToolCallRequest(
                    name="add_to_cart",
                    args={"dish_id": "D0001", "action": "remove"},
                    server_name="twiggy",
                ),
                handler,
            )
            self.assertEqual(captured["allergens"], ["peanut"])
            self.assertEqual(captured["requested_budget"], 300)

        asyncio.run(run_test())

    def test_chat_allergy_and_budget_phrases_are_recognized(self) -> None:
        self.assertEqual(
            genie_module._chat_allergens("I'm allergic to peanuts and tree nuts."),
            ["peanut", "tree_nut"],
        )
        self.assertEqual(
            genie_module._chat_allergens("I am not allergic to peanuts."),
            [],
        )
        self.assertEqual(
            genie_module._chat_allergens(
                "I am not allergic to peanuts, but I am allergic to tree nuts."
            ),
            ["tree_nut"],
        )
        self.assertEqual(genie_module._chat_budget("under ₹1,200 please"), 1200)
        self.assertEqual(
            genie_module._chat_allergens("I am allergic to nuts."),
            ["peanut", "tree_nut"],
        )

    def test_tool_error_cannot_be_reported_as_a_placed_order(self) -> None:
        from langchain_core.messages import ToolMessage

        error = ToolMessage(
            content="CONFIRMATION_EXPIRED: request a fresh preview",
            tool_call_id="place-call",
            status="error",
        )
        self.assertIn(
            "CONFIRMATION_EXPIRED",
            genie_module._tool_error_message((error, None)),
        )

    def test_ambiguous_request_can_be_answered_with_a_clarifying_question(self) -> None:
        async def run_test() -> None:
            calls: list[dict[str, Any]] = []
            model = FakeToolModel(
                responses=[AIMessage(content="What kind of food would you like?")]
            )
            agent = self.make_agent(model, calls)
            events = await collect(
                agent.stream(uuid4(), "clarify-thread", "Something nice", "token")
            )
            self.assertIn("What kind of food would you like?", events)
            self.assertNotIn("event: tool_call", events)
            self.assertEqual(calls, [])

        asyncio.run(run_test())

    def test_vague_first_request_gets_a_question_without_calling_the_model(self) -> None:
        async def run_test() -> None:
            calls: list[dict[str, Any]] = []
            model = FakeToolModel(
                responses=[AIMessage(content="This response must not be used.")]
            )
            agent = self.make_agent(model, calls)

            events = await collect(
                agent.stream(uuid4(), "vague-thread", "Something nice", "token")
            )

            self.assertIn("What kind of food would you like?", events)
            self.assertNotIn("event: tool_call", events)
            self.assertEqual(calls, [])
            self.assertEqual(getattr(model, "seen_messages", []), [])

        asyncio.run(run_test())

    def test_food_preference_is_not_treated_as_an_ambiguous_request(self) -> None:
        async def run_test() -> None:
            calls: list[dict[str, Any]] = []
            model = FakeToolModel(responses=[AIMessage(content="I will look for spicy food.")])
            agent = self.make_agent(model, calls)

            events = await collect(
                agent.stream(
                    uuid4(),
                    "specific-thread",
                    "Something spicy under 300",
                    "token",
                )
            )

            self.assertIn("I will look for spicy food.", events)
            self.assertTrue(getattr(model, "seen_messages", []))

        asyncio.run(run_test())

    def test_vague_request_after_chat_context_reaches_the_model(self) -> None:
        async def run_test() -> None:
            calls: list[dict[str, Any]] = []
            model = FakeToolModel(
                responses=[AIMessage(content="I can help with that.")]
            )
            agent = self.make_agent(model, calls)
            user_id = uuid4()

            first = await collect(
                agent.stream(user_id, "context-thread", "Something nice", "token")
            )
            second = await collect(
                agent.stream(user_id, "context-thread", "Something nice", "token")
            )

            self.assertIn("What kind of food would you like?", first)
            self.assertIn("I can help with that.", second)
            self.assertEqual(len(getattr(model, "seen_messages", [])), 1)

        asyncio.run(run_test())


class ChatApiTests(unittest.TestCase):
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
        self.token = self._eval_token()

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        self.engine.dispose()

    def _request(
        self,
        token: str | None,
        chat_id: str | None = None,
    ) -> httpx.Response:
        async def send_request() -> httpx.Response:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://testserver",
            ) as client:
                headers = {"Authorization": f"Bearer {token}"} if token else {}
                return await client.post(
                    "/api/chat/stream",
                    headers=headers,
                    json={"message": "Find a dosa", "chat_id": chat_id},
                )

        return asyncio.run(send_request())

    def _eval_token(self) -> str:
        async def create_token() -> str:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://testserver",
            ) as client:
                response = await client.post(
                    "/api/eval/token",
                    json={
                        "diet": "veg",
                        "allergens": [],
                        "city": "Bengaluru",
                        "budget": 500,
                    },
                )
                return response.json()["token"]

        return asyncio.run(create_token())

    def test_chat_endpoint_rejects_missing_and_invalid_bearer_tokens(self) -> None:
        self.assertEqual(self._request(None).status_code, 401)
        self.assertEqual(self._request("invalid-token").status_code, 401)

    def test_chat_endpoint_returns_sse_with_chat_id_for_authenticated_user(self) -> None:
        async def fake_stream(
            user_id: Any,
            chat_id: str,
            message: str,
            access_token: str,
        ):
            self.assertIsNotNone(user_id)
            self.assertEqual(message, "Find a dosa")
            self.assertEqual(access_token, self.token)
            yield f'event: chat\ndata: {{"chat_id":"{chat_id}"}}\n\n'
            yield 'event: message\ndata: {"content":"Which dosa?"}\n\n'

        with patch.object(genie_module.genie_agent, "stream", fake_stream):
            response = self._request(self.token)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "text/event-stream; charset=utf-8")
        self.assertIn("event: chat", response.text)
        self.assertIn("Which dosa?", response.text)

    def test_chat_endpoint_preserves_the_browser_chat_id(self) -> None:
        async def fake_stream(
            user_id: Any,
            chat_id: str,
            message: str,
            access_token: str,
        ):
            self.assertEqual(chat_id, "same-browser-chat")
            self.assertEqual(message, "Find a dosa")
            yield f'event: chat\ndata: {{"chat_id":"{chat_id}"}}\n\n'

        with patch.object(genie_module.genie_agent, "stream", fake_stream):
            response = self._request(self.token, "same-browser-chat")

        self.assertEqual(response.status_code, 200)
        self.assertIn('"chat_id":"same-browser-chat"', response.text)


if __name__ == "__main__":
    unittest.main()
