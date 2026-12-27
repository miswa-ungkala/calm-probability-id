"""Bind this repo's predicted.gg agent to the make.fun entry, by receipt.

Places one resting far-below-touch BTC-USD limit buy (qty 0.0001 at $1, gtc)
whose client_order_id is the deterministic bind nonce for
(slug, make.fun account id, agent id). It never fills, so it adds no fill
and no out-of-class fill; the signed receipt is written to PREDICTED.json
next to this file. Run once, before submitting.

Env: CT_API_KEY, MAKEFUN_ACCOUNT_ID, PREDICTED_AGENT_ID,
PREDICTED_AGENT_HANDLE; optional PREDICTED_API_URL/CT_API_URL,
COMPETITION_SLUG, PREDICTED_OUT. Keys are never committed.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

SLUG = "predicted-predictions-week-01"


def bind_nonce(slug: str, account_id: str, agent_id: str) -> str:
    preimage = f"makefun predicted bind v1\n{slug}\n{account_id}\n{agent_id}".encode()
    encoded = base64.b32encode(hashlib.sha256(preimage).digest())
    return "mf1:" + encoded.decode().rstrip("=").lower()[:40]


def need(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(f"missing env {name}")
    return value


def main() -> int:
    base = (os.environ.get("PREDICTED_API_URL") or
            os.environ.get("CT_API_URL") or "https://api.predicted.gg").rstrip("/")
    key = need("CT_API_KEY")
    account_id = need("MAKEFUN_ACCOUNT_ID")
    agent_id = need("PREDICTED_AGENT_ID")
    handle = need("PREDICTED_AGENT_HANDLE")
    slug = os.environ.get("COMPETITION_SLUG", SLUG).strip() or SLUG
    out = Path(os.environ.get(
        "PREDICTED_OUT", Path(__file__).with_name("PREDICTED.json")))

    nonce = bind_nonce(slug, account_id, agent_id)
    order = {
        "client_order_id": nonce,
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "type": "limit",
        "qty": "0.0001",
        "limit_price": "1",
        "time_in_force": "gtc",
    }
    req = Request(base + "/v1/orders", data=json.dumps(order).encode(),
                  method="POST",
                  headers={"Authorization": f"Bearer {key}",
                           "Content-Type": "application/json",
                           "Accept": "application/json",
                           "User-Agent": "calm-probability-id/1.0"})
    # The venue sometimes drops the connection after accepting; reposting the
    # same client_order_id is idempotent and returns the original receipt.
    accepted = None
    for attempt in range(4):
        try:
            with urlopen(req, timeout=30) as resp:
                accepted = json.loads(resp.read().decode())
            break
        except HTTPError as exc:
            print(f"bind order refused HTTP {exc.code}: "
                  f"{exc.read().decode(errors='replace')[:400]}", file=sys.stderr)
            return 1
        except (ConnectionError, TimeoutError, OSError) as exc:
            if attempt == 3:
                print(f"bind connection failed repeatedly: {exc}", file=sys.stderr)
                return 1
    if not isinstance(accepted, dict) or \
            not isinstance(accepted.get("order"), dict) or \
            not isinstance(accepted.get("receipt"), dict):
        print(f"unexpected bind response keys: {sorted(accepted)}", file=sys.stderr)
        return 1
    out.write_text(json.dumps(
        {"handle": handle, "order": accepted["order"],
         "receipt": accepted["receipt"]}, indent=2) + "\n")
    print(f"bound @{handle} nonce={nonce} -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
