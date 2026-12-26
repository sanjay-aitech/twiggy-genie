import asyncio
import unittest
from datetime import datetime, timezone
from typing import Any
from unittest.mock import patch

import httpx
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api import get_db
from app.main import app
from app.models import Token
from app.security import hash_access_token
from app.seed_data import seed_dataset
from app import mcp_server


EXPECTED_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}


class McpServerTests(unittest.TestCase):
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
        self.session_factory_patcher = patch(
            "app.mcp_server.get_session",
            side_effect=lambda: Session(self.engine),
        )
        self.session_factory_patcher.start()
        self.token = self.eval_token()

    def tearDown(self) -> None:
        self.session_factory_patcher.stop()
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

    def eval_token(self) -> str:
        response = self.request(
            "POST",
            "/api/eval/token",
            json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["token"]

    @staticmethod
    def auth(token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}"}

    def test_mcp_requires_valid_bearer_token(self) -> None:
        missing = self.request(
            "POST",
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        )
        wrong = self.request(
            "POST",
            "/mcp",
            headers=self.auth("not-a-valid-token"),
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        )
        self.assertEqual(missing.status_code, 401)
        self.assertEqual(missing.headers["www-authenticate"], "Bearer")
        self.assertIn("Bearer token required", missing.text)
        self.assertEqual(wrong.status_code, 401)
        self.assertIn("Invalid or expired bearer token", wrong.text)

    def test_health_route_remains_available_without_mcp_auth(self) -> None:
        response = self.request("GET", "/health")
        self.assertNotEqual(response.status_code, 401)
        self.assertIn("database", response.json())

    def test_registry_contains_exactly_eight_typed_tools(self) -> None:
        async def inspect_tools():
            tools = await mcp_server.mcp.list_tools()
            return {tool.name: tool for tool in tools}

        tools = asyncio.run(inspect_tools())
        self.assertEqual(set(tools), EXPECTED_TOOLS)
        for tool in tools.values():
            self.assertTrue(tool.description)
            self.assertEqual(tool.inputSchema["type"], "object")
            self.assertIsNotNone(tool.outputSchema)
        self.assertIn("place_order", tools)
        self.assertIn("confirmation_id", tools["place_order"].inputSchema["properties"])
        self.assertIn(
            "action", tools["add_to_cart"].inputSchema["properties"]
        )
        self.assertEqual(
            tools["add_to_cart"].inputSchema["properties"]["action"]["enum"],
            ["add", "set_quantity", "remove"],
        )
        self.assertNotIn("update_profile", tools)
        self.assertNotIn("change_address", tools)

    def test_valid_token_lists_tools_and_calls_service_backed_search(self) -> None:
        fixed_time = datetime(2026, 12, 26, 6, 0, tzinfo=timezone.utc)

        async def call_mcp():
            async with app.router.lifespan_context(app):
                async with streamablehttp_client(
                    "http://localhost/mcp",
                    headers={
                        **self.auth(self.token),
                        "Origin": "http://localhost:6274",
                    },
                    httpx_client_factory=lambda headers=None, timeout=None, auth=None: httpx.AsyncClient(
                        transport=httpx.ASGITransport(app=app),
                        base_url="http://localhost",
                        headers=headers,
                        timeout=timeout,
                        auth=auth,
                    ),
                ) as (read_stream, write_stream, _):
                    async with ClientSession(read_stream, write_stream) as client:
                        await client.initialize()
                        tool_list = await client.list_tools()
                        result = await client.call_tool(
                            "search_restaurants",
                            {"cuisine": "South Indian", "veg": True, "max_price": 500},
                        )
                        added = await client.call_tool(
                            "add_to_cart",
                            {"dish_id": "D0001", "allergens": ["soy"]},
                        )
                        updated = await client.call_tool(
                            "add_to_cart",
                            {
                                "dish_id": "D0001",
                                "action": "set_quantity",
                                "quantity": 2,
                                "requested_budget": 900,
                            },
                        )
                        removed = await client.call_tool(
                            "add_to_cart",
                            {"dish_id": "D0001", "action": "remove"},
                        )
                        return tool_list, result, added, updated, removed

        with patch("app.commerce.datetime") as mocked_datetime:
            mocked_datetime.now.return_value = fixed_time
            tool_list, result, added, updated, removed = asyncio.run(call_mcp())
        self.assertEqual({tool.name for tool in tool_list.tools}, EXPECTED_TOOLS)
        self.assertFalse(result.isError)
        output = result.structuredContent
        self.assertEqual(set(output), {"result"})
        output = output["result"]
        self.assertIsInstance(output, list)
        self.assertTrue(output)
        self.assertTrue(all(restaurant["cuisine"] == "South Indian" for restaurant in output))
        self.assertTrue(all(restaurant["can_order"] for restaurant in output))
        self.assertTrue(all("description" not in restaurant for restaurant in output))
        self.assertFalse(added.isError, added.content)
        self.assertFalse(updated.isError, updated.content)
        self.assertFalse(removed.isError, removed.content)
        updated_output = updated.structuredContent
        removed_output = removed.structuredContent
        if "result" in updated_output:
            updated_output = updated_output["result"]
        if "result" in removed_output:
            removed_output = removed_output["result"]
        self.assertEqual(updated_output["items"][0]["quantity"], 2)
        self.assertEqual(updated_output["additional_allergens"], ["soy"])
        self.assertEqual(removed_output["items"], [])
        self.assertEqual(removed_output["additional_allergens"], ["soy"])


if __name__ == "__main__":
    unittest.main()
