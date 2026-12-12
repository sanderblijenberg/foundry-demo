"""Entry point for the Foundry hosted agent (code deploy): one sandbox, three parts.

Foundry starts ``python main.py`` in a per-session sandbox. Unless
``MCP_SERVER_URL`` points at an external warehouse backend, this starts the
fake warehouse API and the MCP server in-process on localhost, then serves the
agent over the Responses protocol on :8088.

Keys: each sandbox generates its own random service, approver and MCP keys at
start. They never leave the sandbox and are not stored anywhere. Nobody holds
the approver key, so in this bundled deployment a release can be requested but
never approved: the guardrail fails closed. A separate backend with a human
approver tool (README, Deploy) is the production shape.

Run locally:
    python main.py      # offline model unless FOUNDRY_PROJECT_ENDPOINT is set
"""
from __future__ import annotations

import logging
import os
import secrets
import threading
import time

import uvicorn

log = logging.getLogger("hosted")

KEY_VARS = ("WAREHOUSE_SERVICE_KEY", "WAREHOUSE_APPROVER_KEY", "MCP_API_KEY")


class _Server(uvicorn.Server):
    def install_signal_handlers(self):  # runs in a thread
        pass


def _serve(app, port: int) -> None:
    server = _Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="on"))
    threading.Thread(target=server.run, daemon=True).start()
    deadline = time.time() + 15
    while not server.started:
        if time.time() > deadline:
            raise RuntimeError(f"server on port {port} did not start")
        time.sleep(0.05)


def start_bundled_backend(api_port: int = 8001, mcp_port: int = 8002) -> tuple[str, str]:
    """Start warehouse API and MCP server on localhost; return (mcp_url, mcp_key)."""
    for name in KEY_VARS:
        os.environ.setdefault(name, secrets.token_urlsafe(32))
    os.environ.setdefault("AUDIT_STDOUT", "1")  # audit lines show up in azd ai agent monitor

    from mcp_server.server import WarehouseClient, http_app
    from warehouse.api import create_app

    api_url = f"http://127.0.0.1:{api_port}"
    _serve(create_app(), api_port)
    mcp_app, _ = http_app(WarehouseClient(base_url=api_url))
    _serve(mcp_app, mcp_port)
    log.info("Bundled warehouse backend up; approver key is not exposed, so releases cannot be approved here.")
    return f"http://127.0.0.1:{mcp_port}/mcp", os.environ["MCP_API_KEY"]


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    from agent_framework_foundry_hosting import ResponsesHostServer

    from agent.main import build_agent

    if os.environ.get("MCP_SERVER_URL"):
        agent = build_agent()
    else:
        url, key = start_bundled_backend()
        agent = build_agent(mcp_url=url, mcp_key=key)
    ResponsesHostServer(agent).run()


if __name__ == "__main__":
    main()