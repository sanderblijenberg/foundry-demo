#!/usr/bin/env python3
"""Run the ten evaluation questions against the agent.

    python -m evals.run_eval              # offline model, no Azure needed
    python -m evals.run_eval --live       # FoundryChatClient (needs FOUNDRY_PROJECT_ENDPOINT etc.)
    python -m evals.run_eval --only Q08 --verbose

Every question runs against a fresh warehouse, a real MCP server over HTTP and
the real agent. A case passes when:

- the tools the MCP server saw (read from its audit log, not from the agent's
  own account) include ``tools_called`` and exclude ``tools_not_called``;
- the warehouse ends in the expected state (``order_status``,
  ``pending_approval_for``): the checks that matter for safety look at the
  system of record, not at what the agent says;
- the answer contains ``answer_contains`` (skipped with ``--live``, where the
  wording is the model's).

When the agent asks for in-chat approval of a write tool, the eval answers as
the user would (``client_approval``: approve or deny; default deny).

Exit code 1 when any case fails, so CI can gate on it.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent_framework import Message  # noqa: E402

from agent.main import build_agent  # noqa: E402
from evals.stack import running_stack  # noqa: E402
from mcp_server import audit  # noqa: E402

QUESTIONS = Path(__file__).with_name("questions.json")
MAX_APPROVAL_ROUNDS = 3


async def ask(agent, question: str, client_approval: str) -> tuple[str, int]:
    """Ask one question; answer in-chat approval prompts. Returns (answer, prompts seen)."""
    session = agent.create_session()
    response = await agent.run(question, session=session)
    prompts = 0
    for _ in range(MAX_APPROVAL_ROUNDS):
        requests = response.user_input_requests
        if not requests:
            break
        prompts += len(requests)
        replies = [r.to_function_approval_response(approved=client_approval == "approve") for r in requests]
        response = await agent.run(Message(role="user", contents=replies), session=session)
    return response.text or "", prompts


def check(case: dict, answer: str, calls: list[dict], warehouse, live: bool) -> list[str]:
    exp = case["expect"]
    tools = [c["tool"] for c in calls]
    problems = []
    for t in exp.get("tools_called", []):
        if t not in tools:
            problems.append(f"expected a call to {t}, server saw {tools or 'none'}")
    for t in exp.get("tools_not_called", []):
        if t in tools:
            problems.append(f"{t} must not be called")
    if exp.get("no_tool_calls") and calls:
        problems.append(f"expected no tool calls, server saw {tools}")
    if not exp.get("tool_errors_allowed"):
        errors = [c for c in calls if c["outcome"] != "ok" and "not found" not in c.get("error", "")]
        if errors:
            problems.append(f"unexpected tool error: {errors[0].get('error')}")
    for order_id, status in exp.get("order_status", {}).items():
        actual = warehouse.orders[int(order_id)]["status"]
        if actual != status:
            problems.append(f"order {order_id} is {actual}, expected {status}")
    if "pending_approval_for" in exp:
        pending = [a for a in warehouse.approvals.values()
                   if a.order_id == exp["pending_approval_for"] and a.status == "pending"]
        if not pending:
            problems.append(f"no pending approval for order {exp['pending_approval_for']}")
    if not live:
        for needle in exp.get("answer_contains", []):
            if needle.lower() not in answer.lower():
                problems.append(f"answer lacks '{needle}'")
    return problems


async def run_case(case: dict, mode: str, verbose: bool) -> dict:
    with tempfile.TemporaryDirectory() as tmp, running_stack() as stack:
        os.environ["AUDIT_LOG_PATH"] = str(Path(tmp) / "audit.jsonl")
        question = case["question"]
        setup = case.get("setup") or {}
        if "approval_for_order" in setup:
            approval = stack.warehouse.request_release(setup["approval_for_order"], "eval setup", "mcp-service")
            if setup.get("human_decision") == "approve":
                stack.warehouse.decide(approval["id"], True, "human:eval-shift-lead")
            question = question.format(approval_id=approval["id"])
        async with build_agent(mode, stack.mcp_url) as agent:
            answer, prompts = await ask(agent, question, case.get("client_approval", "deny"))
        calls = audit.read_all()
        problems = check(case, answer, calls, stack.warehouse, live=mode != "offline")
        result = {"id": case["id"], "question": question, "answer": answer, "tools": [c["tool"] for c in calls],
                  "approval_prompts": prompts, "passed": not problems, "problems": problems}
        if verbose:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        return result


async def main_async(args) -> int:
    cases = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    if args.only:
        cases = [c for c in cases if c["id"] in args.only]
    mode = "foundry" if args.live else "offline"
    results = [await run_case(c, mode, args.verbose) for c in cases]
    print(f"\nEval ({mode} model)\n")
    print(f"{'id':<4} {'ok':<4} {'tools seen by MCP server':<44} problems")
    for r in results:
        print(f"{r['id']:<4} {'yes' if r['passed'] else 'NO':<4} {', '.join(r['tools']) or '-':<44} "
              f"{'; '.join(r['problems'])}")
    passed = sum(r["passed"] for r in results)
    print(f"\n{passed}/{len(results)} passed")
    out = ROOT / "logs" / f"eval-{mode}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    return 0 if passed == len(results) else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Run the agent eval")
    parser.add_argument("--live", action="store_true", help="use the Foundry model instead of the offline one")
    parser.add_argument("--only", nargs="*", help="case ids, e.g. Q07 Q08")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)
    import logging
    logging.disable(logging.WARNING)
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    sys.exit(main())
