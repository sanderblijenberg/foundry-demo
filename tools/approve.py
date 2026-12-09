#!/usr/bin/env python3
"""The human side of a release: list pending approvals and decide them.

This tool holds the APPROVER key. The agent and the MCP server never have it.

    python tools/approve.py list
    python tools/approve.py approve APR-1A2B3C4D --as sander
    python tools/approve.py reject  APR-1A2B3C4D --as sander

Environment: WAREHOUSE_API_URL (default http://127.0.0.1:8001), WAREHOUSE_APPROVER_KEY.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import httpx


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Decide order-release approvals")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="show pending approvals")
    for name in ("approve", "reject"):
        p = sub.add_parser(name)
        p.add_argument("approval_id")
        p.add_argument("--as", dest="approver", required=True, help="your name, written to the record")
    args = parser.parse_args(argv)

    base = os.environ.get("WAREHOUSE_API_URL", "http://127.0.0.1:8001")
    headers = {"X-Api-Key": os.environ.get("WAREHOUSE_APPROVER_KEY", "dev-approver-key")}
    with httpx.Client(base_url=base, headers=headers, timeout=10) as client:
        if args.cmd == "list":
            resp = client.get("/approver/approvals", params={"status": "pending"})
        else:
            resp = client.post(f"/approver/approvals/{args.approval_id}",
                               json={"approve": args.cmd == "approve", "approver": args.approver})
    print(json.dumps(resp.json(), indent=2))
    return 0 if resp.is_success else 1


if __name__ == "__main__":
    sys.exit(main())
