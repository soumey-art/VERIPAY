"""Test setup: fake Bitcoin node + throw-away SQLite database. Must run BEFORE app is imported."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # so `import app` works from any folder

_tmp = tempfile.mkdtemp(prefix="veripay_test_")
os.environ["NODE_MODE"] = "fake"
os.environ["NETWORK"] = "regtest"
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["REQUIRED_CONFS"] = "3"
os.environ["FAKE_BLOCK_SECOND"] = "100000"      # blocks only appear when a test calls /dev/mine

import itertools
import pytest
from embit import bip32
from embit.networks import NETWORKS
from embit.psbt import PSBT
from fastapi.testclient import TestClient

from app.fake_node import CUSTOMER_SEED_HEX
from app.main import app

_counter = itertools.count()
ROOT = bip32.HDKey.from_seed(bytes.fromhex(CUSTOMER_SEED_HEX), version=NETWORKS["regtest"]["xprv"])


class Helper:
    def __init__(self, client):
        self.c = client

    def call(self, method, path, token=None, **kw):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return self.c.request(method, "/api/v1" + path, headers=headers, **kw)

    def signup(self, role):
        n = next(_counter)
        r = self.call("POST", "/auth/register", json={"email": f"{role}{n}@test.com", "password": "password123", "role": role})
        assert r.status_code == 200, r.text
        return r.json()["access_token"]

    def invoice(self, merchant, sats=150_000, label="test"):
        r = self.call("POST", "/invoices", merchant, json={"amount_sat": sats, "description": label})
        assert r.status_code == 200, r.text
        return r.json()["id"]

    def issued_psbt(self, customer, invoice_id):
        return self.call("GET", f"/invoices/{invoice_id}", customer).json()["psbt"]

    @staticmethod
    def sign(psbt_b64):
        p = PSBT.from_string(psbt_b64)
        assert p.sign_with(ROOT) > 0
        return p.to_string()

    def submit(self, customer, invoice_id, signed):
        r = self.call("POST", "/payments/verify", customer, json={"invoice_id": invoice_id, "signed_psbt": signed})
        assert r.status_code == 200, r.text
        return r.json()

    def status(self, token, invoice_id):
        d = self.call("GET", f"/invoices/{invoice_id}", token).json()
        return d["status"], d["confirmations"]


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def h(client):
    return Helper(client)


@pytest.fixture()
def merchant(h):
    return h.signup("merchant")


@pytest.fixture()
def customer(h):
    return h.signup("customer")


def check(result, name):
    """Return the 'passed' flag of one named check."""
    return next(c["passed"] for c in result["checks"] if c["name"] == name)