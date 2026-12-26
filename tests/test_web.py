import asyncio
import unittest
from typing import Any

import httpx

from app.main import app


class WebPageTests(unittest.TestCase):
    def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        async def send_request() -> httpx.Response:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                return await client.request(method, url, **kwargs)

        return asyncio.run(send_request())

    def test_home_page_and_assets_are_served_by_fastapi(self) -> None:
        page = self.request("GET", "/")
        script = self.request("GET", "/static/app.js")
        stylesheet = self.request("GET", "/static/styles.css")

        self.assertEqual(page.status_code, 200, page.text)
        self.assertNotIn("www-authenticate", page.headers)
        self.assertIn("text/html", page.headers["content-type"])
        self.assertIn('/static/app.js', page.text)
        self.assertIn("Twiggy Genie", page.text)
        self.assertEqual(script.status_code, 200, script.text)
        self.assertIn("/api/chat/stream", script.text)
        self.assertEqual(stylesheet.status_code, 200, stylesheet.text)
        self.assertIn("@media (max-width: 680px)", stylesheet.text)


if __name__ == "__main__":
    unittest.main()
