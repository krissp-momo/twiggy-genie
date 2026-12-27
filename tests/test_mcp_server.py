from __future__ import annotations

import os
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.mcp_server import _build_transport_security, mcp_server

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


@pytest.fixture(scope="module")
def client():
    # StreamableHTTPSessionManager.run() is single-use per server instance.
    with TestClient(app) as c:
        yield c


def test_health_still_works(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}


def test_mcp_registers_exact_eight_tools_with_no_user_id():
    tools = mcp_server._tool_manager.list_tools()
    names = {t.name for t in tools}
    assert names == EXPECTED_TOOLS
    for tool in tools:
        props = (tool.parameters or {}).get("properties", {})
        for key in props:
            assert "user_id" not in key.lower(), f"Tool {tool.name} must not accept user_id"
            assert "userid" not in key.lower(), f"Tool {tool.name} must not accept userId"


def test_mcp_exact_path_rejects_missing_bearer_without_redirect(client):
    resp = client.post(
        "/mcp",
        headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        follow_redirects=False,
    )
    assert resp.status_code == 401


def test_mcp_rejects_invalid_bearer_token(client):
    with patch("app.services.get_user_by_api_token", return_value=None):
        resp = client.post(
            "/mcp",
            headers={
                "Authorization": "Bearer tg_invalid",
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            follow_redirects=False,
        )
        assert resp.status_code == 401


def test_mcp_lists_tools_with_valid_bearer_token(client):
    fake_user = {"id": "user-test-1", "email": "test@twiggy.local", "is_eval": False}
    with patch("app.services.get_user_by_api_token", return_value=fake_user):
        resp = client.post(
            "/mcp",
            headers={
                "Authorization": "Bearer tg_valid",
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            follow_redirects=False,
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        returned_names = {t["name"] for t in body["result"]["tools"]}
        assert returned_names == EXPECTED_TOOLS


def test_mcp_call_tool_uses_bearer_user_and_returns_structured_error(client):
    fake_user = {"id": "user-test-1", "email": "test@twiggy.local", "is_eval": False}
    from app.services import ServiceError

    with (
        patch("app.services.get_user_by_api_token", return_value=fake_user),
        patch(
            "app.services.place_order",
            side_effect=ServiceError("INVALID_CONFIRMATION", "Invalid confirmation_id."),
        ) as mock_place,
    ):
        resp = client.post(
            "/mcp",
            headers={
                "Authorization": "Bearer tg_valid",
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "place_order", "arguments": {"confirmation_id": "cfm_fake"}},
            },
            follow_redirects=False,
        )
        assert resp.status_code == 200, resp.text
        mock_place.assert_called_once_with("user-test-1", "cfm_fake", request_budget=None)
        sc = resp.json()["result"]["structuredContent"]
        assert sc["ok"] is False
        assert sc["error"]["code"] == "INVALID_CONFIRMATION"


def test_render_external_hostname_allowed():
    with patch.dict(os.environ, {"RENDER_EXTERNAL_HOSTNAME": "twiggy-genie.onrender.com"}):
        sec = _build_transport_security()
        assert "twiggy-genie.onrender.com" in sec.allowed_hosts
        assert "https://twiggy-genie.onrender.com" in sec.allowed_origins
