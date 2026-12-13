from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from warehouse import store as store_mod
from warehouse.api import create_app
from warehouse.store import Warehouse, WarehouseError

SERVICE = {"X-Api-Key": "dev-service-key"}
APPROVER = {"X-Api-Key": "dev-approver-key"}


@pytest.fixture
def wh():
    return Warehouse.from_seed()


@pytest.fixture
def api(wh):
    return TestClient(create_app(wh))


def approved(wh, order_id=1045):
    a = wh.request_release(order_id, "test", "mcp-service")
    wh.decide(a["id"], True, "human:tester")
    return a["id"]


def test_seed_is_synthetic(wh):
    assert all("(fictional)" in o["customer"] for o in wh.orders.values())


def test_release_needs_a_human_approval(wh):
    with pytest.raises(WarehouseError, match="human must approve"):
        wh.release(1045, "APR-00000000")
    pending = wh.request_release(1045, "test", "mcp-service")
    with pytest.raises(WarehouseError, match="pending, not approved"):
        wh.release(1045, pending["id"])
    assert wh.orders[1045]["status"] == "on_hold"


def test_approved_release_works_once(wh):
    approval_id = approved(wh)
    assert wh.release(1045, approval_id)["status"] == "released"
    with pytest.raises(WarehouseError):
        wh.release(1045, approval_id)


def test_approval_is_bound_to_its_order(wh):
    approval_id = approved(wh, 1045)
    with pytest.raises(WarehouseError, match="not 1047"):
        wh.release(1047, approval_id)
    assert wh.orders[1047]["status"] == "on_hold"


def test_rejected_and_expired_approvals_do_not_work(wh, monkeypatch):
    a = wh.request_release(1045, "test", "mcp-service")
    wh.decide(a["id"], False, "human:tester")
    with pytest.raises(WarehouseError, match="rejected"):
        wh.release(1045, a["id"])
    b = approved(wh, 1047)
    monkeypatch.setattr(store_mod, "APPROVAL_TTL", timedelta(seconds=-1))
    with pytest.raises(WarehouseError, match="expired"):
        wh.release(1047, b)


def test_requester_cannot_approve_own_request(wh):
    a = wh.request_release(1045, "test", "mcp-service")
    with pytest.raises(WarehouseError, match="cannot approve their own"):
        wh.decide(a["id"], True, "mcp-service")


def test_only_on_hold_orders_can_be_released(wh):
    with pytest.raises(WarehouseError, match="only on_hold"):
        wh.request_release(1042, "test", "mcp-service")


def test_api_requires_a_key(api):
    assert api.get("/orders/1042").status_code == 401
    assert api.get("/orders/1042", headers={"X-Api-Key": "wrong"}).status_code == 401
    assert api.get("/orders/1042", headers=SERVICE).json()["status"] == "picking"


def test_service_key_cannot_approve(api):
    a = api.post("/orders/1045/release-requests", json={"reason": "credit ok"}, headers=SERVICE).json()
    r = api.post(f"/approver/approvals/{a['id']}", json={"approve": True, "approver": "x"}, headers=SERVICE)
    assert r.status_code == 401


def test_approver_key_cannot_read_or_release(api):
    assert api.get("/orders/1042", headers=APPROVER).status_code == 401
    assert api.post("/orders/1045/release", json={"approval_id": "APR-00000000"},
                    headers=APPROVER).status_code == 401


def test_full_release_flow_over_http(api):
    a = api.post("/orders/1045/release-requests", json={"reason": "credit ok"}, headers=SERVICE).json()
    assert api.get("/approver/approvals", headers=APPROVER).json()[0]["id"] == a["id"]
    d = api.post(f"/approver/approvals/{a['id']}", json={"approve": True, "approver": "sander"}, headers=APPROVER)
    assert d.json()["decided_by"] == "human:sander"
    r = api.post("/orders/1045/release", json={"approval_id": a["id"]}, headers=SERVICE)
    assert r.status_code == 200 and r.json()["status"] == "released"


def test_production_refuses_development_keys(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    with pytest.raises(RuntimeError, match="development API keys"):
        create_app()


def test_keys_must_differ(monkeypatch):
    monkeypatch.setenv("WAREHOUSE_SERVICE_KEY", "same")
    monkeypatch.setenv("WAREHOUSE_APPROVER_KEY", "same")
    with pytest.raises(RuntimeError, match="must differ"):
        create_app()


def test_search_stock_falls_back_to_distinctive_token():
    w = Warehouse.from_seed()
    assert [s["sku"] for s in w.search_stock("LED-lampen E27")] == ["SKU-4001"]
    assert w.search_stock("kartonnen dozen") == []
