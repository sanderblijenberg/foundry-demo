"""Start the warehouse API and the MCP server on free localhost ports, in-process.

Used by the eval and the end-to-end tests, so they exercise real HTTP, the
real MCP protocol and the real API-key checks without anything to install.
"""
from __future__ import annotations

import contextlib
import socket
import threading
import time
from dataclasses import dataclass

import uvicorn

from mcp_server.server import WarehouseClient, http_app
from warehouse.api import create_app
from warehouse.store import Warehouse


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _Server(uvicorn.Server):
    def install_signal_handlers(self):  # running in a thread
        pass


def _serve(app, port: int) -> tuple[_Server, threading.Thread]:
    server = _Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="on"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 15
    while not server.started:
        if time.time() > deadline:
            raise RuntimeError(f"server on port {port} did not start")
        time.sleep(0.05)
    return server, thread


@dataclass
class Stack:
    warehouse: Warehouse
    api_url: str
    mcp_url: str


@contextlib.contextmanager
def running_stack():
    warehouse = Warehouse.from_seed()
    api_port, mcp_port = _free_port(), _free_port()
    api_url = f"http://127.0.0.1:{api_port}"
    mcp_app, _ = http_app(WarehouseClient(base_url=api_url))
    servers = [_serve(create_app(warehouse), api_port), _serve(mcp_app, mcp_port)]
    try:
        yield Stack(warehouse=warehouse, api_url=api_url, mcp_url=f"http://127.0.0.1:{mcp_port}/mcp")
    finally:
        for server, thread in servers:
            server.should_exit = True
        for server, thread in servers:
            thread.join(timeout=5)
