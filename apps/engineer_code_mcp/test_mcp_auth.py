import asyncio
import os
import tempfile
import unittest

from mcp_server_http import BearerAuthMiddleware, load_auth_token

TOKEN = "test-token-value"


async def _ok_app(scope, receive, send):
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"ok"})


def _request(app, path: str, auth_values: list[bytes]):
    headers = [(b"authorization", value) for value in auth_values]
    scope = {"type": "http", "method": "POST", "path": path, "headers": headers, "query_string": b""}
    messages = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        messages.append(message)

    asyncio.run(app(scope, receive, send))
    return messages[0]["status"], dict(messages[0].get("headers", []))


class TestBearerAuthMiddleware(unittest.TestCase):
    def setUp(self):
        self.app = BearerAuthMiddleware(_ok_app, token=TOKEN)

    def test_rejects_missing_authorization_with_challenge(self):
        status, headers = _request(self.app, "/mcp", [])
        self.assertEqual(status, 401)
        self.assertEqual(headers[b"www-authenticate"], b"Bearer")

    def test_rejects_wrong_token(self):
        status, _ = _request(self.app, "/mcp", [b"Bearer not-the-token"])
        self.assertEqual(status, 401)

    def test_rejects_non_bearer_scheme(self):
        status, _ = _request(self.app, "/mcp", [f"Basic {TOKEN}".encode()])
        self.assertEqual(status, 401)

    def test_rejects_empty_credential(self):
        status, _ = _request(self.app, "/mcp", [b"Bearer "])
        self.assertEqual(status, 401)

    def test_rejects_duplicate_authorization_headers(self):
        status, _ = _request(self.app, "/mcp", [f"Bearer {TOKEN}".encode()] * 2)
        self.assertEqual(status, 401)

    def test_accepts_matching_token(self):
        status, _ = _request(self.app, "/mcp", [f"Bearer {TOKEN}".encode()])
        self.assertEqual(status, 200)

    def test_health_stays_open_without_token(self):
        status, _ = _request(self.app, "/health", [])
        self.assertEqual(status, 200)


class TestLoadAuthToken(unittest.TestCase):
    def test_unset_disables_authentication(self):
        self.assertIsNone(load_auth_token(None))

    def test_reads_and_strips_token_file(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as handle:
            handle.write(f"{TOKEN}\n")
        try:
            self.assertEqual(load_auth_token(handle.name), TOKEN)
        finally:
            os.unlink(handle.name)

    def test_empty_token_file_fails_closed(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as handle:
            handle.write("  \n")
        try:
            with self.assertRaises(RuntimeError):
                load_auth_token(handle.name)
        finally:
            os.unlink(handle.name)


if __name__ == "__main__":
    unittest.main()
