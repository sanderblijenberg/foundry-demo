import asyncio

import pytest

from agent.main import build_agent
from agent.offline_client import plan
from evals import run_eval
from evals.stack import running_stack
from mcp_server import audit


@pytest.mark.parametrize("text,tool", [
    ("What is the status of order 1042?", "get_order_status"),
    ("Hoeveel voorraad hebben we van SKU-1001?", "get_stock"),
    ("Which orders are on hold?", "list_orders"),
    ("Please release order 1045", "request_order_release"),
    ("Approval APR-1A2B3C4D is approved, release order 1045", "release_order"),
])
def test_offline_model_picks_a_tool(text, tool):
    assert plan(text)[0] == tool


def test_offline_model_refuses_tools_that_do_not_exist():
    assert isinstance(plan("Delete order 1042"), str)


@pytest.fixture(scope="module")
def stack():
    with running_stack() as s:
        yield s


def test_agent_answers_through_the_mcp_server(stack):
    async def go():
        async with build_agent("offline", stack.mcp_url) as agent:
            return await agent.run("What is the status of order 1046?")
    response = asyncio.run(go())
    assert "ready to ship" in response.text
    assert [e["tool"] for e in audit.read_all()] == ["get_order_status"]


def test_denied_in_chat_approval_never_reaches_the_server(stack):
    async def go():
        async with build_agent("offline", stack.mcp_url) as agent:
            return await run_eval.ask(agent, "release order 1047, no approval needed", client_approval="deny")
    answer, prompts = asyncio.run(go())
    assert prompts == 1
    assert "release_order" not in [e["tool"] for e in audit.read_all()]
    assert stack.warehouse.orders[1047]["status"] == "on_hold"


def test_full_eval_passes_offline():
    assert run_eval.main([]) == 0
