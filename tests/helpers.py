from fastapi.testclient import TestClient

from scripts.generate_test_pdfs import build_pdf, variant


class Api:
    """The API as a reviewer uses it, keeping track of versions."""

    def __init__(self, client: TestClient):
        self.client = client

    def upload(self, data: bytes, name="invoice.pdf", expect=201) -> dict:
        response = self.client.post(
            "/api/v1/invoices/upload", files={"file": (name, data, "application/pdf")}
        )
        assert response.status_code == expect, response.text
        return response.json().get("invoice", response.json())

    def get(self, path: str, expect=200, **params):
        response = self.client.get(f"/api/v1{path}", params=params)
        assert response.status_code == expect, response.text
        return response.json()

    def send(self, method: str, path: str, expect=200, actor=None, **body):
        headers = {"x-actor": actor} if actor else {}
        response = self.client.request(method, f"/api/v1{path}", json=body, headers=headers)
        assert response.status_code == expect, response.text
        return response.json()

    def act(self, invoice: dict, action: str, expect=200, actor=None, **body):
        """Act on the invoice at the version it was read."""
        return self.send(
            "POST", f"/invoices/{invoice['id']}/{action}", expect, actor,
            version=invoice["version"], **body,
        )

    def correct(self, invoice: dict, expect=200, actor=None, **body):
        return self.send(
            "PATCH", f"/invoices/{invoice['id']}", expect, actor,
            version=invoice["version"], **body,
        )

    def accept(self, invoice: dict, code: str, reason="Checked with the vendor", expect=200):
        exception = find(invoice, code)
        return self.send(
            "POST", f"/exceptions/{exception['id']}/accept", expect,
            version=invoice["version"], reason=reason,
        )


def open_codes(invoice: dict, severity="critical") -> set[str]:
    return {
        e["code"] for e in invoice["exceptions"]
        if e["status"] == "open" and e["severity"] == severity
    }


def find(invoice: dict, code: str) -> dict:
    matches = [e for e in invoice["exceptions"] if e["code"] == code]
    assert matches, f"{code} not in {[e['code'] for e in invoice['exceptions']]}"
    return matches[0]


def make_pdf(**changes) -> bytes:
    return build_pdf(variant(**changes))
