"""In-memory warehouse: orders, stock and release approvals.

This stands in for the system of record (in real life a WMS on Dynamics 365
Business Central). The release rules live HERE, not in the agent or the MCP
server, so no client can skip them:

- Only an order that is ``on_hold`` can be released.
- A release needs an approval that a human approver granted for exactly that
  order, that has not been used before and has not expired.
- The party that requests an approval can never grant it (separate roles).
"""
from __future__ import annotations

import re

import copy
import json
import secrets
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

SEED_PATH = Path(__file__).with_name("seed.json")
APPROVAL_TTL = timedelta(minutes=30)
ORDER_STATUSES = ("received", "picking", "on_hold", "released", "ready_to_ship", "shipped", "cancelled")


class WarehouseError(Exception):
    """A request the warehouse refuses. ``code`` maps to an HTTP status."""

    def __init__(self, message: str, code: int = 400):
        super().__init__(message)
        self.code = code


def _now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class Approval:
    id: str
    order_id: int
    reason: str
    requested_by: str
    requested_at: datetime
    status: str = "pending"  # pending, approved, rejected, used
    decided_by: str | None = None
    decided_at: datetime | None = None
    used_at: datetime | None = None

    def to_dict(self) -> dict:
        def ts(d):
            return d.isoformat() if d else None
        return {
            "id": self.id, "order_id": self.order_id, "reason": self.reason, "status": self.status,
            "requested_by": self.requested_by, "requested_at": ts(self.requested_at),
            "decided_by": self.decided_by, "decided_at": ts(self.decided_at), "used_at": ts(self.used_at),
            "expires_at": ts(self.requested_at + APPROVAL_TTL),
        }


@dataclass
class Warehouse:
    orders: dict[int, dict] = field(default_factory=dict)
    stock: dict[str, dict] = field(default_factory=dict)
    approvals: dict[str, Approval] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @classmethod
    def from_seed(cls, path: Path = SEED_PATH) -> "Warehouse":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(
            orders={o["id"]: o for o in data["orders"]},
            stock={s["sku"]: s for s in data["stock"]},
        )

    # ---- reads -------------------------------------------------------------

    def get_order(self, order_id: int) -> dict:
        order = self.orders.get(order_id)
        if order is None:
            raise WarehouseError(f"Order {order_id} not found", 404)
        return copy.deepcopy(order)

    def list_orders(self, status: str | None = None, limit: int = 20) -> list[dict]:
        if status is not None and status not in ORDER_STATUSES:
            raise WarehouseError(f"Unknown status '{status}'. Use one of: {', '.join(ORDER_STATUSES)}")
        rows = [o for o in self.orders.values() if status is None or o["status"] == status]
        return copy.deepcopy(sorted(rows, key=lambda o: o["id"])[:limit])

    def get_stock(self, sku: str) -> dict:
        item = self.stock.get(sku)
        if item is None:
            raise WarehouseError(f"SKU {sku} not found", 404)
        out = dict(item)
        out["available"] = item["on_hand"] - item["reserved"]
        return out

    def search_stock(self, text: str, limit: int = 10) -> list[dict]:
        words = text.lower().split()
        haystack = {sku: (s["sku"] + " " + s["description"]).lower() for sku, s in self.stock.items()}
        hits = [sku for sku, h in haystack.items() if all(w in h for w in words)]
        if not hits:
            # Fallback for mixed-language names ("LED-lampen E27"): match on a distinctive token,
            # preferring tokens with a digit (sizes, codes) over plain words of 3+ letters.
            tokens = [t for t in re.split(r"[^a-z0-9]+", text.lower()) if len(t) >= 3]
            coded = [t for t in tokens if any(c.isdigit() for c in t)]
            for group in (coded, tokens):
                hits = [sku for sku, h in haystack.items() if any(re.search(rf"\b{re.escape(t)}\b", h) for t in group)]
                if hits:
                    break
        return [self.get_stock(sku) for sku in hits[:limit]]

    def get_approval(self, approval_id: str) -> dict:
        approval = self.approvals.get(approval_id)
        if approval is None:
            raise WarehouseError(f"Approval {approval_id} not found", 404)
        return approval.to_dict()

    def list_approvals(self, status: str | None = None) -> list[dict]:
        return [a.to_dict() for a in self.approvals.values() if status is None or a.status == status]

    # ---- the one write path ------------------------------------------------

    def request_release(self, order_id: int, reason: str, requested_by: str) -> dict:
        with self._lock:
            order = self.get_order(order_id)
            if order["status"] != "on_hold":
                raise WarehouseError(f"Order {order_id} is '{order['status']}', only on_hold orders can be released", 409)
            approval = Approval(
                id="APR-" + secrets.token_hex(4).upper(), order_id=order_id, reason=reason[:500],
                requested_by=requested_by, requested_at=_now(),
            )
            self.approvals[approval.id] = approval
            return approval.to_dict()

    def decide(self, approval_id: str, approve: bool, decided_by: str) -> dict:
        with self._lock:
            approval = self.approvals.get(approval_id)
            if approval is None:
                raise WarehouseError(f"Approval {approval_id} not found", 404)
            if approval.status != "pending":
                raise WarehouseError(f"Approval {approval_id} is already {approval.status}", 409)
            if decided_by == approval.requested_by:
                raise WarehouseError("The requester cannot approve their own request", 403)
            approval.status = "approved" if approve else "rejected"
            approval.decided_by = decided_by
            approval.decided_at = _now()
            return approval.to_dict()

    def release(self, order_id: int, approval_id: str) -> dict:
        with self._lock:
            order = self.orders.get(order_id)
            if order is None:
                raise WarehouseError(f"Order {order_id} not found", 404)
            approval = self.approvals.get(approval_id)
            if approval is None:
                raise WarehouseError(f"No approval {approval_id}: a human must approve the release first", 403)
            if approval.order_id != order_id:
                raise WarehouseError(f"Approval {approval_id} is for order {approval.order_id}, not {order_id}", 403)
            if approval.status != "approved":
                raise WarehouseError(f"Approval {approval_id} is {approval.status}, not approved", 403)
            if _now() > approval.requested_at + APPROVAL_TTL:
                raise WarehouseError(f"Approval {approval_id} has expired", 403)
            if order["status"] != "on_hold":
                raise WarehouseError(f"Order {order_id} is '{order['status']}', only on_hold orders can be released", 409)
            order["status"] = "released"
            order.pop("hold_reason", None)
            approval.status = "used"
            approval.used_at = _now()
            return copy.deepcopy(order)
