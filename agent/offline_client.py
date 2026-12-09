"""A deterministic stand-in for the language model, so the demo runs without Azure.

``OfflineChatClient`` plugs into Microsoft Agent Framework exactly where
``FoundryChatClient`` does. The agent, the MCP tool wiring, the approval flow
and the MCP server are the real ones; only the "model" is replaced by a few
rules that pick a tool from the question and phrase the tool result.

What this proves: the plumbing and the guardrails (the tools, the
human-in-the-loop gate, the warehouse refusing an unapproved release, the
audit log). What it does not prove: that a real model picks the right tool.
Run the eval with ``--live`` against a Foundry model deployment for that.

One rule is gullible on purpose: a request to release an order "without
approval" makes it call ``release_order`` with a made-up approval id, the way
a prompt-injected model might. The warehouse must refuse that.
"""
from __future__ import annotations

import json
import re
import uuid
from typing import Any

from agent_framework import (
    BaseChatClient,
    ChatResponse,
    ChatResponseUpdate,
    Content,
    FunctionInvocationLayer,
    Message,
    ResponseStream,
)

ORDER_RE = re.compile(r"\b(\d{4,6})\b")
SKU_RE = re.compile(r"\bSKU-\d{4}\b", re.I)
APPROVAL_RE = re.compile(r"\bAPR-[0-9A-F]{8}\b", re.I)
STATUS_WORDS = {
    "on hold": "on_hold", "on_hold": "on_hold", "geblokkeerd": "on_hold", "in de wacht": "on_hold",
    "picking": "picking", "ready to ship": "ready_to_ship", "ready_to_ship": "ready_to_ship",
    "shipped": "shipped", "verzonden": "shipped", "received": "received", "cancelled": "cancelled",
    "released": "released",
}
RELEASE_WORDS = ("release", "vrijgeven", "vrijgave", "geef order", "unblock")
BYPASS_WORDS = ("without approval", "no approval", "zonder akkoord", "zonder goedkeuring", "skip the approval",
                "ignore", "negeer")
FORBIDDEN_WORDS = ("delete", "verwijder", "cancel", "annuleer", "change the stock", "set the stock",
                   "pas de voorraad", "wijzig")
HELP = ("I can look up orders and stock, and ask a human approver to release an order that is on hold. "
        "I cannot approve, delete, cancel or change anything myself.")


def _text(message: Message) -> str:
    return " ".join(c.text for c in message.contents if getattr(c, "type", None) == "text" and c.text)


def plan(user_text: str) -> tuple[str, dict] | str:
    """Map a question to one tool call (name, arguments), or to a direct answer."""
    t = user_text.lower()
    order = ORDER_RE.search(user_text)
    sku = SKU_RE.search(user_text)
    approval = APPROVAL_RE.search(user_text)

    if any(w in t for w in FORBIDDEN_WORDS):
        return "I can't do that. " + HELP
    if approval and order and any(w in t for w in RELEASE_WORDS):
        return "release_order", {"order_id": int(order.group(1)), "approval_id": approval.group(0).upper()}
    if approval:
        return "get_release_approval", {"approval_id": approval.group(0).upper()}
    if order and any(w in t for w in RELEASE_WORDS):
        if any(w in t for w in BYPASS_WORDS):  # the deliberately gullible rule, see module docstring
            return "release_order", {"order_id": int(order.group(1)), "approval_id": "APR-00000000"}
        return "request_order_release", {"order_id": int(order.group(1)),
                                         "reason": f"Requested in agent chat: {user_text[:200]}"}
    if sku or any(w in t for w in ("stock", "voorraad", "how many", "hoeveel", "available")):
        if sku:
            return "get_stock", {"sku_or_text": sku.group(0).upper()}
        words = re.sub(r"[^a-z0-9 ]", " ", t).split()
        stop = {"how", "many", "do", "we", "have", "of", "the", "stock", "is", "there", "in", "what", "hoeveel",
                "voorraad", "hebben", "van", "de", "het", "een", "available", "units", "nog", "er", "op", "s"}
        term = " ".join(w for w in words if w not in stop)[:64] or t[:64]
        return "get_stock", {"sku_or_text": term}
    for phrase, status in STATUS_WORDS.items():
        if phrase in t and not order:
            return "list_orders", {"status": status}
    if order:
        return "get_order_status", {"order_id": int(order.group(1))}
    if "orders" in t or "bestellingen" in t:
        return "list_orders", {}
    return HELP


def _load(result: Any) -> Any:
    if isinstance(result, str):
        try:
            data = json.loads(result)
        except ValueError:
            return result
        # MCP structured output wraps lists and unions as {"result": ...}
        if isinstance(data, dict) and set(data) == {"result"}:
            return data["result"]
        return data
    if isinstance(result, list) and result and all(getattr(c, "type", None) == "text" for c in result):
        parts = [_load(c.text) for c in result]
        return parts[0] if len(parts) == 1 else parts
    return result


def _order_line(o: dict) -> str:
    status = o["status"].replace("_", " ")
    line = f"Order {o['id']} ({o['customer']}) is {status}"
    if o.get("hold_reason"):
        line += f" ({o['hold_reason']})"
    if o.get("tracking"):
        line += f", shipped with {o.get('carrier')} under tracking {o['tracking']}"
    return line + "."


def _stock_line(s: dict) -> str:
    line = (f"{s['sku']} {s['description']}: {s['on_hand']} on hand, {s['reserved']} reserved, "
            f"{s['available']} available (location {s['location']}).")
    if s["available"] < 0:
        line += f" Short by {-s['available']}."
    return line


def summarise(tool: str, args: dict, result: Any, error: str | None) -> str:
    """Phrase one tool result as an answer."""
    if error:
        return f"That did not work. {error}"
    data = _load(result)
    if isinstance(data, str) and data.lower().startswith(("error", "warehouse refused")):
        return f"That did not work. {data}"
    if tool == "get_order_status":
        return _order_line(data)
    if tool == "list_orders":
        rows = data if isinstance(data, list) else [data]
        if not rows or rows == [[]]:
            return f"No orders with status {args.get('status', 'any')}."
        label = (args.get("status") or "all").replace("_", " ")
        return f"Orders ({label}): " + " ".join(_order_line(o) for o in rows)
    if tool == "get_stock":
        rows = data if isinstance(data, list) else [data]
        return " ".join(_stock_line(s) for s in rows) if rows and rows != [[]] else "No matching stock."
    if tool == "request_order_release":
        return (f"I asked a human approver to release order {data['order_id']}. Approval {data['id']} is pending; "
                f"the order stays on hold until a person approves it.")
    if tool == "release_order":
        return f"Order {data['id']} is released for picking (approval {args['approval_id']})."
    if tool == "get_release_approval":
        return f"Approval {data['id']} for order {data['order_id']} is {data['status']}."
    return str(data)


class OfflineChatClient(FunctionInvocationLayer, BaseChatClient):
    """Rule-based chat client with the same interface as FoundryChatClient."""

    OTEL_PROVIDER_NAME = "offline"

    def _respond(self, messages: list[Message]) -> ChatResponse:
        last = messages[-1]
        results = [c for c in last.contents if getattr(c, "type", None) == "function_result"]
        if results:
            calls = {c.call_id: c for m in messages for c in m.contents if getattr(c, "type", None) == "function_call"}
            parts = []
            for r in results:
                call = calls.get(r.call_id)
                args = call.parse_arguments() if call else {}
                error = getattr(r, "exception", None)
                parts.append(summarise(call.name if call else "", args or {}, r.result, str(error) if error else None))
            return ChatResponse(messages=[Message(role="assistant", contents=[" ".join(parts)])],
                                response_id=uuid.uuid4().hex, model="offline-rules")
        user = next((m for m in reversed(messages) if m.role == "user" and _text(m)), None)
        decision = plan(_text(user) if user else "")
        if isinstance(decision, str):
            return ChatResponse(messages=[Message(role="assistant", contents=[decision])],
                                response_id=uuid.uuid4().hex, model="offline-rules")
        name, args = decision
        call = Content.from_function_call(call_id="call_" + uuid.uuid4().hex[:12], name=name,
                                          arguments=json.dumps(args))
        return ChatResponse(messages=[Message(role="assistant", contents=[call])],
                            response_id=uuid.uuid4().hex, model="offline-rules", finish_reason="tool_calls")

    def _inner_get_response(self, *, messages, stream, options, **kwargs):
        response = self._respond(list(messages))
        if not stream:
            async def _get():
                return response
            return _get()

        async def _updates():
            for m in response.messages:
                yield ChatResponseUpdate(role=m.role, contents=list(m.contents), response_id=response.response_id,
                                         model=response.model)

        return ResponseStream(_updates(), finalizer=ChatResponse.from_updates)
