"""The warehouse side in one ASGI app: the warehouse API plus the MCP server at /mcp.

For a single container (for example Azure Container Apps) behind one HTTPS
ingress. The MCP server reaches the API in-process but still through its HTTP
interface and the service key, so the same role checks apply.

    uvicorn backend:app --host 0.0.0.0 --port 8000
"""
from __future__ import annotations

import httpx

from mcp_server.server import WarehouseClient, http_app
from warehouse.api import _keys, create_app

warehouse_app = create_app()
service_key, _ = _keys()
mcp_app, _server = http_app(
    WarehouseClient(base_url="http://warehouse", api_key=service_key,
                    transport=httpx.ASGITransport(app=warehouse_app)),
    host="0.0.0.0",
)


async def app(scope, receive, send):
    if scope["type"] == "lifespan":  # the MCP session manager needs its lifespan
        await mcp_app(scope, receive, send)
    elif scope["path"] == "/mcp" or scope["path"].startswith("/mcp/"):
        await mcp_app(scope, receive, send)
    else:
        await warehouse_app(scope, receive, send)
