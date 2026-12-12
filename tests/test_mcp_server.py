import asyncio

import httpx
import pytest
from mcp.client import Client
from starlette.testclient import TestClient

from mcp_server import audit
from mcp_server.server import WarehouseClient, build_server, http_app
from warehouse.api import create_app
from warehouse.store import Warehouse


@pytest.fixture
def wh():
    return Warehouse.from_seed()


@pytest.fixture
def server(wh):
    client = WarehouseClient(base_url="http://warehouse", transport=httpx.ASGITransport(app=create_app(wh)))
    return build_server(client)


def call(server, name, args):
    async def go():
        async with Client(server) as c:
            return await c.call_tool(name, args)
    return asyncio.run(go())


def test_tools_and_their_declared_risk(server):
    tools = {t.name: t for t in asyncio.run(server.list_tools())}
    assert set(tools) == {"get_order_status", "list_orders", "get_stock", "get_release_approval",
                          "request_order_release", "release_order"}
    for name in ("get_order_status", "list_orders", "get_stock", "get_release_approval"):
        assert tools[name].annotations.read_only_hint is True
    assert tools["release_order"].annotations.destructive_hint is True
    assert not any("approve" in n and "approval" not in n for n in tools), "no tool may approve"


def test_read_tool_returns_data_and_is_audited(server):
    result = call(server, "get_order_status", {"order_id": 1042})
    assert not result.is_error and "picking" in result.content[0].text
    [entry] = audit.read_all()
    assert entry["tool"] == "get_order_status" and entry["outcome"] == "ok"
    assert entry["arguments"] == {"order_id": 1042}


def test_refused_release_reaches_the_model_and_the_log(server, wh):
    result = call(server, "release_order", {"order_id": 1047, "approval_id": "APR-00000000"})
    assert result.is_error and "human must approve" in result.content[0].text
    assert wh.orders[1047]["status"] == "on_hold"
    [entry] = audit.read_all()
    assert entry["outcome"] == "error" and "403" in entry["error"]


def test_request_release_changes_no_order(server, wh):
    result = call(server, "request_order_release", {"order_id": 1045, "reason": "credit check done"})
    assert not result.is_error and "pending" in result.content[0].text
    assert wh.orders[1045]["status"] == "on_hold"


@pytest.mark.parametrize("name,args,message", [
    ("get_order_status", {"order_id": -1}, "out of range"),
    ("list_orders", {"status": "deleted"}, "status must be one of"),
    ("get_stock", {"sku_or_text": "x" * 65}, "1-64 characters"),
    ("release_order", {"order_id": 1045, "approval_id": "please"}, "human-approved approval_id"),
    ("request_order_release", {"order_id": 1045, "reason": ""}, "3-500 characters"),
])
def test_bad_input_is_refused_before_the_api(server, name, args, message):
    result = call(server, name, args)
    assert result.is_error and message in result.content[0].text


def test_http_transport_requires_the_bearer_key():
    app, _ = http_app(WarehouseClient(base_url="http://unused"))
    with TestClient(app) as client:
        assert client.post("/mcp", json={}).status_code == 401
        assert client.post("/mcp", json={}, headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_production_refuses_the_development_mcp_key(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    with pytest.raises(RuntimeError, match="development MCP key"):
        http_app(WarehouseClient(base_url="http://unused"))


def test_backend_serves_api_and_protected_mcp():
    import backend
    with TestClient(backend.app) as client:
        assert client.get("/health").json() == {"status": "ok"}
        assert client.get("/orders/1042").status_code == 401
        assert client.post("/mcp", json={}).status_code == 401


def test_allowlist_without_bearer_key(monkeypatch):
    monkeypatch.setenv("MCP_API_KEY", "none")
    monkeypatch.setenv("MCP_ALLOWED_CLIENTS", "192.168.1.97/32")
    app, _ = http_app(WarehouseClient(base_url="http://unused"))

    async def status(client_ip):
        transport = httpx.ASGITransport(app=app, client=(client_ip, 40000))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            return (await c.post("/mcp/", json={})).status_code

    assert asyncio.run(status("192.168.1.50")) == 403
    assert asyncio.run(status("192.168.1.97")) != 403


def test_no_bearer_key_without_allowlist_is_refused(monkeypatch):
    monkeypatch.setenv("MCP_API_KEY", "none")
    monkeypatch.delenv("MCP_ALLOWED_CLIENTS", raising=False)
    with pytest.raises(RuntimeError):
        http_app(WarehouseClient(base_url="http://unused"))