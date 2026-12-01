from __future__ import annotations

import argparse
import os
from dataclasses import dataclass


@dataclass
class Settings:
    # Over HTTP (inside the web process, config/asgi.py) the API is called
    # in-process at this base URL (mcp_server/inprocess.py), so only its
    # scheme and host matter. Over stdio it's the real vtodo to call.
    api_url: str
    # Only for stdio, where the whole process acts as one fixed vtodo account.
    # Over HTTP each caller signs in with OAuth instead -- see
    # mcp_server/server.py:_VtodoTokenVerifier.
    api_token: str | None = None
    # The canonical public URL MCP clients use to reach the streamable-HTTP
    # endpoint (with its "/mcp" path). It's the OAuth resource identifier
    # (RFC 8707/9728) of the tokens they're given.
    resource_server_url: str = ""

    @property
    def whoami_url(self) -> str:
        return f"{self.api_url}/api/v1/mcp/whoami/"

    @property
    def issuer_url(self) -> str:
        """The vtodo Django app's OAuth authorization server identity --
        must exactly match the `issuer` django-oauth-toolkit reports at
        /.well-known/oauth-authorization-server (config/urls.py)."""
        return f"{self.api_url}/o"


def load_settings() -> Settings:
    """Settings from the environment, read when mcp_server.server is imported.
    Nothing here is required, so the web process can import the server."""
    api_url = os.environ.get("VTODO_API_URL", "http://localhost:8000").rstrip("/")
    return Settings(
        api_url=api_url,
        api_token=os.environ.get("VTODO_API_TOKEN") or None,
        resource_server_url=os.environ.get("VTODO_MCP_PUBLIC_URL", f"{api_url}/mcp"),
    )


def load_stdio_settings(argv: list[str] | None = None) -> Settings:
    """Settings for `python -m mcp_server`: stdio, as one vtodo account."""
    parser = argparse.ArgumentParser(description="vtodo MCP server (stdio)")
    parser.add_argument("--api-url", default=None, help="vtodo base URL")
    parser.add_argument("--api-token", default=None, help="vtodo API token")
    args, _ = parser.parse_known_args(argv)

    settings = load_settings()
    if args.api_url:
        settings.api_url = args.api_url.rstrip("/")
    if args.api_token:
        settings.api_token = args.api_token
    if not settings.api_token:
        raise ValueError("An API token is required. Set VTODO_API_TOKEN or pass --api-token.")
    return settings
