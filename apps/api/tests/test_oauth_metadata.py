"""Regression coverage for the RFC 8414 / RFC 9728 well-known metadata
documents that let remote MCP clients (e.g. Claude, or Meta's "Muse") discover
our OAuth endpoints instead of requiring a manually pasted API key. See
config/urls.py and config/settings.py:OAUTH2_PROVIDER for how these are wired
up, and mcp_server/config.py:Settings.issuer_url for the value the MCP server
itself expects the `issuer` field to match.
"""

import pytest

# Both RFC 8414 mount points django-oauth-toolkit gives us: at the domain
# root (strict form, reflecting the /o issuer path back per RFC 8414 §3.1)
# and under /o/ (the compatibility form some clients probe for instead).
AUTH_SERVER_METADATA_PATHS = [
    "/.well-known/oauth-authorization-server/o",
    "/o/.well-known/oauth-authorization-server",
]

PROTECTED_RESOURCE_METADATA_PATHS = [
    "/.well-known/oauth-protected-resource/o",
    "/o/.well-known/oauth-protected-resource",
]


@pytest.mark.parametrize("path", AUTH_SERVER_METADATA_PATHS)
def test_authorization_server_metadata_is_public_and_well_formed(client, path):
    response = client.get(path)

    assert response.status_code == 200
    data = response.json()

    # Must match mcp_server/config.py:Settings.issuer_url exactly, or the MCP
    # server's own protected-resource metadata will point clients at an
    # authorization server whose issuer doesn't match what it advertises.
    assert data["issuer"].endswith("/o")
    assert data["authorization_endpoint"] == f"{data['issuer']}/authorize/"
    assert data["token_endpoint"] == f"{data['issuer']}/token/"
    assert "registration_endpoint" in data  # DCR_ENABLED lets clients self-register
    assert "tasks" in data["scopes_supported"]
    assert data["response_types_supported"] == ["code"]
    assert "S256" in data["code_challenge_methods_supported"]
    # RFC 9700 gates in OAUTH2_PROVIDER lock these grant types out.
    assert "implicit" not in data["grant_types_supported"]
    assert "password" not in data["grant_types_supported"]


@pytest.mark.parametrize("path", PROTECTED_RESOURCE_METADATA_PATHS)
def test_protected_resource_metadata_is_public_and_well_formed(client, path):
    response = client.get(path)

    assert response.status_code == 200
    data = response.json()

    assert data["resource"].endswith("/o")
    assert data["authorization_servers"] == [data["resource"]]
    assert "tasks" in data["scopes_supported"]
    assert "header" in data["bearer_methods_supported"]


def test_authorization_server_metadata_matches_across_both_mount_points(client):
    """The root-mounted (RFC 8414 path-insertion) and /o/-mounted
    (compatibility) forms must describe the same authorization server, since
    clients are free to probe either one."""
    root_data = client.get("/.well-known/oauth-authorization-server/o").json()
    prefixed_data = client.get("/o/.well-known/oauth-authorization-server").json()

    assert root_data == prefixed_data
