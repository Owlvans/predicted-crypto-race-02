"""Bind-by-receipt helper: place the far-below-touch resting limit order
carrying the deterministic mf1:<base32> nonce and write PREDICTED.json.

Env: CT_API_KEY, MAKEFUN_ACCOUNT_ID, PREDICTED_AGENT_ID, PREDICTED_AGENT_HANDLE.
"""
import base64
import hashlib
import json
import os
import urllib.request

SLUG = os.environ.get("COMPETITION_SLUG", "predicted-crypto-race-02")
API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")


def nonce(slug: str, account_id: str, agent_id: str) -> str:
    digest = hashlib.sha256(
        f"makefun predicted bind v1\n{slug}\n{account_id}\n{agent_id}".encode()).digest()
    return "mf1:" + base64.b32encode(digest).decode().rstrip("=").lower()[:40]


def main() -> None:
    payload = {
        "client_order_id": nonce(SLUG, os.environ["MAKEFUN_ACCOUNT_ID"],
                                 os.environ["PREDICTED_AGENT_ID"]),
        "symbol": "BTC-USD", "asset_class": "crypto", "side": "buy",
        "type": "limit", "qty": "0.0001", "limit_price": "1",
        "time_in_force": "gtc",
    }
    req = urllib.request.Request(
        f"{API}/v1/orders", data=json.dumps(payload).encode(), method="POST",
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {os.environ['CT_API_KEY']}"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        accepted = json.loads(resp.read().decode())
    out = {"handle": os.environ["PREDICTED_AGENT_HANDLE"],
           "order": accepted["order"], "receipt": accepted["receipt"]}
    path = os.path.join(os.path.dirname(__file__), "..", "PREDICTED.json")
    with open(path, "w") as fh:
        json.dump(out, fh, indent=2)
        fh.write("\n")
    print(f"wrote {path} nonce={payload['client_order_id']}")


if __name__ == "__main__":
    main()
