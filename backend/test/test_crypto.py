"""Unit tests for the cryptography and security modules (no HTTP, no database)."""
import hashlib

import pytest
from embit import bip32
from embit.networks import NETWORKS
from embit.psbt import PSBT
from embit.transaction import Transaction

from app import security
from app.crypto.ecdsa import verify_p2wpkh_input
from app.crypto.psbt import address_matches_chain, finalize_p2wpkh, txid_of
from app.crypto.sighash import sha256d, sighash_p2wpkh
from app.fake_node import CUSTOMER_SEED_HEX, FakeNode

ROOT = bip32.HDKey.from_seed(bytes.fromhex(CUSTOMER_SEED_HEX), version=NETWORKS["regtest"]["xprv"])


@pytest.fixture()
def signed():
    node = FakeNode()
    addr = node.get_new_address()
    psbt = PSBT.from_string(node.create_funded_psbt(addr, 100_000))
    unsigned_txid = txid_of(psbt.tx)
    psbt.sign_with(ROOT)
    tx, inputs = finalize_p2wpkh(psbt)
    return tx, inputs, unsigned_txid


def test_sha256d_known_vector():
    # double SHA-256 of the empty string
    assert sha256d(b"").hex() == "5df6e0e2761359d30a8275058e299fcc0381534545f55cf43e41983f5d4c9456"


def test_valid_signature_verifies(signed):
    tx, inputs, _ = signed
    spk, amount, items = inputs[0]
    ok, _ = verify_p2wpkh_input(tx, 0, spk, amount, items)
    assert ok


def test_changing_an_output_breaks_the_signature(signed):
    tx, inputs, _ = signed
    spk, amount, items = inputs[0]
    tx.vout[0].value -= 1
    ok, _ = verify_p2wpkh_input(tx, 0, spk, amount, items)
    assert not ok


def test_wrong_amount_breaks_the_signature(signed):
    tx, inputs, _ = signed
    spk, amount, items = inputs[0]
    ok, _ = verify_p2wpkh_input(tx, 0, spk, amount + 1, items)      # BIP143 commits to the input amount
    assert not ok


def test_flipped_signature_byte_fails(signed):
    tx, inputs, _ = signed
    spk, amount, (sig, pub) = inputs[0]
    bad = bytearray(sig)
    bad[10] ^= 0x01
    ok, _ = verify_p2wpkh_input(tx, 0, spk, amount, [bytes(bad), pub])
    assert not ok


def test_non_sighash_all_is_rejected(signed):
    tx, inputs, _ = signed
    spk, amount, (sig, pub) = inputs[0]
    ok, why = verify_p2wpkh_input(tx, 0, spk, amount, [sig[:-1] + b"\x02", pub])
    assert not ok and "SIGHASH_ALL" in why


def test_wrong_pubkey_is_rejected(signed):
    tx, inputs, _ = signed
    spk, amount, (sig, _pub) = inputs[0]
    other = ROOT.derive("m/84h/1h/0h/0/5").key.get_public_key().sec()
    ok, why = verify_p2wpkh_input(tx, 0, spk, amount, [sig, other])
    assert not ok and "does not match" in why


def test_sighash_changes_with_every_field(signed):
    tx, inputs, _ = signed
    spk, amount, _ = inputs[0]
    base = sighash_p2wpkh(tx, 0, amount, spk[2:])
    assert sighash_p2wpkh(tx, 0, amount + 1, spk[2:]) != base
    tx.locktime += 1
    assert sighash_p2wpkh(tx, 0, amount, spk[2:]) != base


def test_txid_ignores_witness(signed):
    tx, _, unsigned_txid = signed
    assert txid_of(tx) == unsigned_txid                  # signing must not change the txid
    assert txid_of(Transaction.parse(tx.serialize())) == unsigned_txid


def test_unsigned_psbt_cannot_be_finalized():
    node = FakeNode()
    psbt = PSBT.from_string(node.create_funded_psbt(node.get_new_address(), 100_000))
    with pytest.raises(ValueError):
        finalize_p2wpkh(psbt)


def test_address_network_check():
    assert address_matches_chain("bcrt1qexample", "regtest")
    assert not address_matches_chain("bc1qexample", "regtest")
    assert not address_matches_chain("tb1qexample", "main")


# ---------- passwords and tokens ----------
def test_password_hash_roundtrip():
    stored = security.hash_password("correct horse")
    assert security.check_password("correct horse", stored)
    assert not security.check_password("wrong", stored)


def test_password_hash_is_salted():
    assert security.hash_password("same") != security.hash_password("same")


def test_token_roundtrip_and_tamper():
    tok = security.make_token(7, "customer")
    data = security.read_token(tok)
    assert data["sub"] == "7" and data["role"] == "customer"
    with pytest.raises(Exception):
        security.read_token(tok[:-2] + ("AA" if tok[-2:] != "AA" else "BB"))