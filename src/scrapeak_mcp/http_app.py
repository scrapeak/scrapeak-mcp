"""Hosted Scrapeak MCP server (Streamable HTTP), for clients that connect by URL (claude.ai connectors, ChatGPT, Cursor...).

The user's API key comes from the request, in this order:
  https://app.scrapeak.com/mcp?api_key=KEY
  Authorization: Bearer KEY
  X-API-Key: KEY

Run: scrapeak-mcp-http   (listens on 0.0.0.0:8100, path /mcp)
"""
import os
from urllib.parse import parse_qs

import uvicorn
from mcp.server.transport_security import TransportSecuritySettings

from .server import mcp, request_api_key


def _key_from_scope(scope) -> str | None:
    qs = parse_qs(scope.get("query_string", b"").decode())
    if qs.get("api_key"):
        return qs["api_key"][0]
    headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
    auth = headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return headers.get("x-api-key")


class ApiKeyMiddleware:
    """Puts the request's API key into a ContextVar that the tools read. Validation is left to the Scrapeak API."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        token = request_api_key.set(_key_from_scope(scope) or "")
        try:
            await self.app(scope, receive, send)
        finally:
            request_api_key.reset(token)


def build_app():
    app = mcp.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,  # no session state: safe behind a restart or several workers
        json_response=True,
        # DNS rebinding protection is for servers on localhost; this one is public and every call needs an API key.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    return ApiKeyMiddleware(app)


def main():
    # access_log off: request lines would contain ?api_key=...
    uvicorn.run(build_app(), host="0.0.0.0", port=int(os.environ.get("PORT", "8100")), access_log=False, proxy_headers=True)


if __name__ == "__main__":
    main()
