import requests

BASE = "http://127.0.0.1:8000/api/v1"


class ApiError(Exception):
    pass


def _detail_message(body, status):
    """Turn FastAPI's error body into one readable line. A 422 sends a list of
    validation errors rather than a string, which must not be shown raw."""
    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, str):
        return detail
    if isinstance(detail, list):
        parts = []
        for item in detail:
            if not isinstance(item, dict):
                parts.append(str(item))
                continue
            field = [str(p) for p in item.get("loc", []) if p not in ("body", "query", "path")]
            msg = item.get("msg", "Invalid value")
            msg = msg[0].lower() + msg[1:] if msg else msg
            parts.append(f"{field[-1].capitalize()}: {msg}" if field else msg)
        if parts:
            return "; ".join(parts)
    return f"Request failed ({status})"


class Api:
    def __init__(self):
        self.token = None
        self.role = None
        
    def _req(self, method, path, **kw):
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        try:
            r = requests.request(method, BASE + path, headers=headers, timeout=15, **kw)
        except requests.RequestException as e:
            raise ApiError(f"Cannot reach backend at {BASE} ({e.__class__.__name__})")
        if not r.ok:
            try:
                body = r.json()
            except ValueError:
                body = None
            raise ApiError(_detail_message(body, r.status_code))
        return r.json()
    
    def _auth(self, path, body):
        data = self._req("POST", path, json=body)
        self.token, self.role = data["access_token"], data["role"]
        
    def login(self, email, password):
        self._auth("/auth/login", {"email": email, "password":password})
    
    def register(self, email, password, role):
        self._auth("/auth/register", {"email": email, "password": password, "role": role})
        
    def logout(self):
        self.token = self.role = None
        
    def list_invoices(self):
        return  self._req("GET", "/invoices")
    
    def create_invoice(self, amount_sat, description, customer_email):
        return self._req("POST", "/invoices", json={"amount_sat": amount_sat, "description": description, "customer_email": customer_email})
 
    def get_invoice(self, invoice_id):
        return self._req("GET", f"/invoices/{invoice_id}")
 
    def verify_payment(self, invoice_id, signed_psbt):
        return self._req("POST", "/payments/verify", json={"invoice_id": invoice_id, "signed_psbt": signed_psbt})
 
 
def sats_to_btc(s):
    return f"{s / 1e8:.8f}"