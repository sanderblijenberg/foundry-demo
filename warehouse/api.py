"""HTTP API over the fake warehouse.

Two API keys, two roles (least privilege):

- ``WAREHOUSE_SERVICE_KEY``: what the MCP server holds. It can read orders and
  stock, ask for a release approval and carry out a release that a human
  already approved. It cannot approve anything.
- ``WAREHOUSE_APPROVER_KEY``: what the human approval tool holds. It can list
  and decide approvals and nothing else.

Without the environment variables the API uses well-known development keys and
logs a warning. With ``APP_ENV=production`` it refuses to start on those keys.

Run:  uvicorn warehouse.api:app --port 8001
"""
from __future__ import annotations

import hmac
import logging
import os
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .store import ORDER_STATUSES, Warehouse, WarehouseError

log = logging.getLogger("warehouse")

OrderStatus = Literal[ORDER_STATUSES]  # type: ignore[valid-type]

DEV_SERVICE_KEY = "dev-service-key"
DEV_APPROVER_KEY = "dev-approver-key"


def _keys() -> tuple[str, str]:
    service = os.environ.get("WAREHOUSE_SERVICE_KEY", DEV_SERVICE_KEY)
    approver = os.environ.get("WAREHOUSE_APPROVER_KEY", DEV_APPROVER_KEY)
    dev = service == DEV_SERVICE_KEY or approver == DEV_APPROVER_KEY
    if dev and os.environ.get("APP_ENV") == "production":
        raise RuntimeError("Refusing to start in production with development API keys")
    if dev:
        log.warning("Using development API keys. Never deploy like this.")
    if hmac.compare_digest(service, approver):
        raise RuntimeError("Service key and approver key must differ")
    return service, approver


class ReleaseRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class ReleaseOrder(BaseModel):
    approval_id: str = Field(pattern=r"^APR-[0-9A-F]{8}$")


class Decision(BaseModel):
    approve: bool
    approver: str = Field(min_length=2, max_length=64, pattern=r"^[A-Za-z0-9._@-]+$")


def create_app(warehouse: Warehouse | None = None) -> FastAPI:
    service_key, approver_key = _keys()
    wh = warehouse or Warehouse.from_seed()
    app = FastAPI(title="Demo warehouse API", version="0.1.0",
                  description="Synthetic warehouse for the Foundry MCP demo. No real data.")
    app.state.warehouse = wh

    def require(expected: str, role: str):
        def check(x_api_key: str = Header(default="")):
            if not hmac.compare_digest(x_api_key.encode(), expected.encode()):
                raise HTTPException(status_code=401, detail=f"{role} key required")
            return role
        return check

    service = Depends(require(service_key, "service"))
    approver = Depends(require(approver_key, "approver"))

    @app.exception_handler(WarehouseError)
    async def _warehouse_error(_, exc: WarehouseError):
        return JSONResponse(status_code=exc.code, content={"detail": str(exc)})

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/orders", dependencies=[service])
    def list_orders(status: OrderStatus | None = None,
                    limit: int = Query(default=20, ge=1, le=50)):
        return wh.list_orders(status, limit)

    @app.get("/orders/{order_id}", dependencies=[service])
    def get_order(order_id: int):
        return wh.get_order(order_id)

    @app.get("/stock", dependencies=[service])
    def search_stock(q: str = Query(min_length=1, max_length=64)):
        return wh.search_stock(q)

    @app.get("/stock/{sku}", dependencies=[service])
    def get_stock(sku: str):
        return wh.get_stock(sku)

    @app.post("/orders/{order_id}/release-requests", status_code=201, dependencies=[service])
    def request_release(order_id: int, body: ReleaseRequest):
        return wh.request_release(order_id, body.reason, requested_by="mcp-service")

    @app.post("/orders/{order_id}/release", dependencies=[service])
    def release(order_id: int, body: ReleaseOrder):
        return wh.release(order_id, body.approval_id)

    @app.get("/approvals/{approval_id}", dependencies=[service])
    def approval_status(approval_id: str):
        return wh.get_approval(approval_id)

    @app.get("/approver/approvals", dependencies=[approver])
    def list_approvals(status: str | None = Query(default="pending")):
        return wh.list_approvals(status)

    @app.post("/approver/approvals/{approval_id}", dependencies=[approver])
    def decide(approval_id: str, body: Decision):
        result = wh.decide(approval_id, body.approve, decided_by=f"human:{body.approver}")
        log.info("approval %s %s by %s", approval_id, result["status"], body.approver)
        return result

    return app


app = create_app()
