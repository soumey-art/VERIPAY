import hashlib 
import os 
import threading
import time

from embit import bip32, script
from embit.networks import NETWORKS
from embit.psbt import PSBT, DerivationPath
from embit.script import address_to_scriptpubkey
from embit.transaction import Transaction, TransactionInput, TransactionOutput
from fastapi import APIRouter

from . import config
from .crypto.ecdsa import verify_p2wpkh_input
from .crypto.psbt import txid_of


NET = NETWORKS["regtest"]
PATH = "m/84h/1h/0h/0/0"
FEE = 1_400
#Put CUSTOMER_SEED_HEX in Gui/wallet_key.txt to sign from the GUI.
CUSTOMER_SEED_HEX = hashlib.sha256(b"veripay-offchain-demo-customer").hexdigest()
MERCHANT_SEED_HEX = hashlib.sha256(b"veripay=offchain=demo=merchant").hexdigest()

def _root(seed_hex): 
    return bip32.HDKey.from_seed(bytes.fromhex(seed_hex), version=NET["xprv"])

class FakeNode:
    
    def __init__(self, block_seconds=None):
        self.block_seconds =block_seconds or config.FAKE_BLOCK_SECOND
        self._lock = threading.Lock()
        self._cust_root = _root(CUSTOMER_SEED_HEX)
        child = self._cust_root.derive(PATH)
        self._cust_pub = child.key.get_public_key()
        self._cust_spk = script.p2wpkh(self._cust_pub)
        self._merchant_root = _root(MERCHANT_SEED_HEX)
        self._next_index = int(time.time())
        self.utxos, self.spent, self.txs = {}, set(), {}
        
    def get_chain(self):
        return "regtest"
    
    def get_new_address(self):
        with self._lock:
            idx, self._next_index = self._next_index, self._next_index + 1
            child = self._merchant_root.derive(f"m/84h/1h/0h/0/{idx}")
            return script.p2wpkh(child.key.get_public_key()).address(NET)
        
    def create_funded_psbt(self, address, amount_sat):
        funding = amount_sat + 5_000_000
        prev_txid = os.urandom(32)
        tx = Transaction(version=2, vin=[TransactionInput(prev_txid, 0)], 
                         vout=[TransactionOutput(amount_sat, address_to_scriptpubkey(address)), 
                               TransactionOutput(funding - amount_sat - FEE, self._cust_spk)])
        psbt = PSBT(tx)
        psbt.inputs[0].witness_utxo = TransactionOutput(funding, self._cust_spk)
        psbt.inputs[0].bip32_derivations[self._cust_pub] = DerivationPath(
            self._cust_root.my_fingerprint, bip32.parse_path(PATH))
        with self._lock:
            self.utxos[(prev_txid.hex(), 0)] = (funding, self._cust_spk.data)
        return psbt.to_string()
            
    def test_mempool_accept(self, tx_hex):
        tx = Transaction.parse(bytes.fromhex(tx_hex))
        for i, v in enumerate(tx.vin):
            key = (v.txid.hex(), v.vout)
            if key not in self.utxos:
                return False, "missing-inputs"
            if key in self.spent:
                return False, "txn-mempool-conflict"
            amount, spk = self.utxos[key]
            items = v.witness.items if v.witness is not None else []
            ok, _ = verify_p2wpkh_input(tx, i, spk, amount, items)
            if not ok:
                return False, "mandatory-script-verify-flag-failed"
        return True, ""
    
    def send_raw(self, tx_hex):
        tx = Transaction.parse(bytes.fromhex(tx_hex))
        txid = txid_of(tx)
        with self._lock:
            self.spent.update((v.txid.hex(), v.vout) for v in tx.vin)
            self.txs[txid] = {"t0": time.time(), "offset": 0, "dropped": False, "inputs": [(v.txid.hex(), v.vout) for v in tx.vin]}
        return txid
    
    def confirmation(self, txid):
        t = self.txs.get(txid)
        if t is None or t["dropped"]:
            return None
        return t["offset"] + int((time.time() - t["t0"]) / self.block_seconds)
    
   # ---- demo control ----
    def mine(self, blocks=1):
       with self._lock:
           for t in self.txs.values():
               if not t["dropped"]:
                   t["offset"] += blocks
    
    def reorg(self, drop=False):
        """drop=False: confrimed tx goes back to mempool (0 confirmations).
        drop=True: tx vanishes from the node entirely."""
        with self._lock:
            for t in self.txs.values():
                if drop:
                    t["dropped"] = True
                    self.spent.difference_update(t["inputs"])
                else:
                    t["t0"], t["offset"] = time.time(), 0
                
    def confirmation_of(self, t):
        return t["offset"] + int((time.time() - t["t0"]) / self.block_seconds)


def dev_router(node: FakeNode) -> APIRouter:
    r = APIRouter(tags=["dev (fake node only)"])

    @r.post("/mine")
    def mine(blocks: int = 1):
        node.mine(max(1, min(blocks, 100)))
        return {"mined": blocks}

    @r.post("/reorg")
    def reorg(drop: bool = False):
        node.reorg(drop)
        return {"reorg": "dropped" if drop else "back to mempool"}

    @r.get("/info")
    def info():
        return {"mode": "fake", "block_seconds": node.block_seconds, "customer_seed_hex": CUSTOMER_SEED_HEX}

    return r