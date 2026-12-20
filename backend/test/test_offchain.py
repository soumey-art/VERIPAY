"""Off-chain tests. Run from backend/:   python -m pytest test -v"""
from embit.psbt import PSBT

from conftest import check


# ---------- TC01 valid payment ----------
def test_tc01_valid_payment_is_accepted(h, merchant, customer):
    inv = h.invoice(merchant)
    res = h.submit(customer, inv, h.sign(h.issued_psbt(customer, inv)))
    assert res["ok"] is True
    assert res["status"] == "paid"
    assert all(c["passed"] for c in res["checks"])
    assert len(res["checks"]) == 7


def test_tc01_confirms_after_required_blocks(h, merchant, customer):
    inv = h.invoice(merchant)
    h.submit(customer, inv, h.sign(h.issued_psbt(customer, inv)))
    assert h.status(customer, inv) == ("paid", 0)
    h.call("POST", "/dev/mine?blocks=3")
    assert h.status(customer, inv) == ("confirmed", 3)


# ---------- TC03 tampering ----------
def test_tc03_amount_edited_after_signing_is_rejected(h, merchant, customer):
    inv = h.invoice(merchant)
    p = PSBT.from_string(h.sign(h.issued_psbt(customer, inv)))
    p.outputs[0].value //= 2
    res = h.submit(customer, inv, p.to_string())
    assert res["ok"] is False
    assert check(res, "Signature valid") is False
    assert check(res, "Transaction not modified") is False
    assert res["status"] == "pending"


def test_tc03_output_redirected_to_attacker_is_rejected(h, merchant, customer):
    inv = h.invoice(merchant)
    other = h.invoice(merchant)
    p = PSBT.from_string(h.sign(h.issued_psbt(customer, inv)))
    other_addr = h.call("GET", f"/invoices/{other}", customer).json()["address"]
    from embit.script import address_to_scriptpubkey
    p.outputs[0].script_pubkey = address_to_scriptpubkey(other_addr)
    res = h.submit(customer, inv, p.to_string())
    assert res["ok"] is False
    assert check(res, "Signature valid") is False


def test_unsigned_psbt_is_rejected(h, merchant, customer):
    inv = h.invoice(merchant)
    res = h.submit(customer, inv, h.issued_psbt(customer, inv))
    assert res["ok"] is False
    assert res["checks"][0]["name"] == "Valid signed PSBT"


def test_garbage_psbt_is_rejected(h, merchant, customer):
    inv = h.invoice(merchant)
    res = h.submit(customer, inv, "A" * 50)
    assert res["ok"] is False


# ---------- TC04 wrong invoice ----------
def test_tc04_payment_for_another_invoice_is_rejected(h, merchant, customer):
    a, b = h.invoice(merchant), h.invoice(merchant)
    signed_a = h.sign(h.issued_psbt(customer, a))
    h.issued_psbt(customer, b)                    # make sure B has its own issued PSBT
    res = h.submit(customer, b, signed_a)
    assert res["ok"] is False
    assert check(res, "Destination matches") is False
    assert check(res, "Transaction not modified") is False


# ---------- TC06 duplicate ----------
def test_tc06_same_payment_twice_is_rejected(h, merchant, customer):
    inv = h.invoice(merchant)
    signed = h.sign(h.issued_psbt(customer, inv))
    assert h.submit(customer, inv, signed)["ok"] is True
    again = h.submit(customer, inv, signed)
    assert again["ok"] is False
    assert check(again, "Not a duplicate") is False


# ---------- TC10 reorg ----------
def test_tc10_reorg_resets_status(h, merchant, customer):
    inv = h.invoice(merchant)
    h.submit(customer, inv, h.sign(h.issued_psbt(customer, inv)))
    h.call("POST", "/dev/mine?blocks=3")
    assert h.status(customer, inv)[0] == "confirmed"
    h.call("POST", "/dev/reorg?drop=true")
    assert h.status(customer, inv) == ("pending", 0)


# ---------- amounts ----------
def test_dust_amount_invoice_is_rejected(h, merchant):
    r = h.call("POST", "/invoices", merchant, json={"amount_sat": 100, "description": "dust"})
    assert r.status_code == 422


# ---------- auth and roles ----------
def test_requires_login(h):
    assert h.call("GET", "/invoices").status_code == 401


def test_customer_cannot_create_invoice(h, customer):
    r = h.call("POST", "/invoices", customer, json={"amount_sat": 1000, "description": "x"})
    assert r.status_code == 403


def test_merchant_cannot_submit_payment(h, merchant, customer):
    inv = h.invoice(merchant)
    signed = h.sign(h.issued_psbt(customer, inv))
    r = h.call("POST", "/payments/verify", merchant, json={"invoice_id": inv, "signed_psbt": signed})
    assert r.status_code == 403


def test_wrong_password_is_rejected(h):
    h.signup("merchant")
    r = h.call("POST", "/auth/login", json={"email": "merchant0@test.com", "password": "wrong-password"})
    assert r.status_code == 401


def test_duplicate_email_is_rejected(h):
    body = {"email": "dup@test.com", "password": "password123", "role": "customer"}
    assert h.call("POST", "/auth/register", json=body).status_code == 200
    assert h.call("POST", "/auth/register", json=body).status_code == 409


def test_short_password_is_rejected(h):
    r = h.call("POST", "/auth/register", json={"email": "s@test.com", "password": "123", "role": "customer"})
    assert r.status_code == 422


# ---------- access control: who may see which invoice ----------
def test_other_merchant_cannot_read_my_invoice(h, merchant):
    inv = h.invoice(merchant)
    other_merchant = h.signup("merchant")
    assert h.call("GET", f"/invoices/{inv}", other_merchant).status_code == 404


def test_owner_merchant_can_read_own_invoice(h, merchant):
    inv = h.invoice(merchant)
    assert h.call("GET", f"/invoices/{inv}", merchant).status_code == 200


def test_unpaid_invoice_is_visible_to_customers(h, merchant, customer):
    inv = h.invoice(merchant)
    assert h.call("GET", f"/invoices/{inv}", customer).status_code == 200


def test_paid_invoice_is_hidden_from_other_customers(h, merchant, customer):
    inv = h.invoice(merchant)
    h.submit(customer, inv, h.sign(h.issued_psbt(customer, inv)))
    stranger = h.signup("customer")
    assert h.call("GET", f"/invoices/{inv}", customer).status_code == 200
    assert h.call("GET", f"/invoices/{inv}", stranger).status_code == 404


def test_other_customer_cannot_submit_for_paid_invoice(h, merchant, customer):
    inv = h.invoice(merchant)
    signed = h.sign(h.issued_psbt(customer, inv))
    h.submit(customer, inv, signed)
    stranger = h.signup("customer")
    r = h.call("POST", "/payments/verify", stranger, json={"invoice_id": inv, "signed_psbt": signed})
    assert r.status_code == 404