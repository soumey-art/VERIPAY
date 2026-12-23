"""Off-chain demo. Needs the backend running with NODE_MODE=fake:
    $env:NODE_MODE="fake"; python -m uvicorn app.main:app
then in a second terminal (same venv, from the backend folder):  python demo_offchain.py
Runs: normal payment, reorg (TC10), tampered transaction (TC03), duplicate (TC06), wrong invoice (TC04).
"""
import time 
import requests
from embit import bip32
from embit.networks import NETWORKS
from embit.psbt import PSBT

from app.fake_node import CUSTOMER_SEED_HEX

BASE = "http://127.0.0.1:8000/api/v1"
ROOT = bip32.HDKey.from_seed(bytes.fromhex(CUSTOMER_SEED_HEX), version=NETWORKS["regtest"]["xprv"])
stamp = int(time.time())


def call(method, path, token=None, **kw):
    h = {"Authorization": f"Bearer {token}"} if token else {}
    r = requests.request(method, BASE + path, headers=h, timeout=20, **kw)
    r.raise_for_status()
    return r.json()


def signup(role):
    return call("POST", "/auth/register", json={"email": f"{role}{stamp}@demo.com", "password": "password123", "role": role})["access_token"]


def new_invoice(merchant, sats, label):
    return call("POST", "/invoices", merchant, json={"amount_sat": sats, "description": label,
                                                     "customer_email": f"customer{stamp}@demo.com"})["id"]


def issued_psbt(customer, invoice_id):
    return call("GET", f"/invoices/{invoice_id}", customer)["psbt"]


def sign(psbt_b64):
    p = PSBT.from_string(psbt_b64)
    p.sign_with(ROOT)
    return p.to_string()


def submit(customer, invoice_id, signed):
    return call("POST", "/payments/verify", customer, json={"invoice_id": invoice_id, "signed_psbt": signed})


def status(customer, invoice_id):
    d = call("GET", f"/invoices/{invoice_id}", customer)
    return d["status"], d["confirmations"]


def show(title, result):
    print(f"\n=== {title}")
    for c in result["checks"]:
        print(f"  [{'PASS' if c['passed'] else 'FAIL'}] {c['name']:<26} {c.get('detail', '')}")
    print(f"  -> accepted: {result['ok']}   invoice status: {result['status']}")


merchant, customer = signup("merchant"), signup("customer")

# 1. Normal payment
inv1 = new_invoice(merchant, 150_000, "Coffee beans")
signed1 = sign(issued_psbt(customer, inv1))
show("1. Valid payment (TC01)", submit(customer, inv1, signed1))
call("POST", "/dev/mine?blocks=3")
print("  after mining 3 blocks:", status(customer, inv1))

# 2. Reorg
call("POST", "/dev/reorg?drop=true")
print("\n=== 2. Block reorganised away (TC10)\n  status after reorg:", status(customer, inv1))

# 3. Tampered transaction: attacker halves the amount AFTER the customer signed
inv2 = new_invoice(merchant, 150_000, "Tamper test")
p = PSBT.from_string(sign(issued_psbt(customer, inv2)))
p.outputs[0].value //= 2
show("3. Amount edited after signing (TC03)", submit(customer, inv2, p.to_string()))

# 4. Duplicate: the first payment submitted again
show("4. Same payment submitted twice (TC06)", submit(customer, inv1, signed1))

# 5. Wrong invoice: pay for invoice A, submit it against invoice B
inv3, inv4 = new_invoice(merchant, 150_000, "Invoice A"), new_invoice(merchant, 150_000, "Invoice B")
signed_a = sign(issued_psbt(customer, inv3))
issued_psbt(customer, inv4)
show("5. Payment for another invoice's address (TC04)", submit(customer, inv4, signed_a))
