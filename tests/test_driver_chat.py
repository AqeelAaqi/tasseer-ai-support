import httpx
import pytest
from fastapi.testclient import TestClient

from app.api import chat as chat_api
from app.core.config import settings
from app.integrations import ai
from app.main import app
from app.skills.context import DriverContext, DriverEarnings

CTX = DriverContext(
    driver_id=20, driver_name="Khalid", commission_due_sar="34.50",
    earnings=DriverEarnings(
        wallet_available_to_withdraw_sar="362.50", received_this_month_sar="520.00", received_last_month_sar="0.00"
    ),
)


@pytest.fixture(autouse=True)
def main_api(monkeypatch):
    """Main API stand-in: each profile endpoint only knows its own user type."""

    async def fake_get(self, url, headers=None):
        owner = "driver-token" if "/api/driver/profile" in url else "customer-token"
        ok = headers["Authorization"] == owner
        return httpx.Response(200, json={"status": ok, "data": {"id": "20", "name": "Khalid"} if ok else None})

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    monkeypatch.setattr(chat_api, "resolve_driver_context", lambda user_id, name, token: CTX)
    monkeypatch.setattr(chat_api, "log_message", lambda *a, **k: None)
    monkeypatch.setattr(settings, "cloudflare_account_id", "acc")
    monkeypatch.setattr(settings, "cloudflare_api_token", "tok")


def _post(path, token, message="How much can I withdraw?"):
    return TestClient(app).post(path, json={"message": message}, headers={"Authorization": f"Bearer {token}"})


def test_driver_gets_reply_with_driver_prompt(monkeypatch):
    sent = {}

    def fake_post(url, **kwargs):
        sent.update(kwargs["json"])
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"reply": "362.50 SAR", "escalate": false}'}}]})

    monkeypatch.setattr(httpx, "post", fake_post)
    resp = _post("/api/support/driver/chat", "driver-token")
    assert resp.json() == {"reply": "362.50 SAR", "escalated": False, "whatsapp_link": None}
    assert "driver app" in sent["messages"][0]["content"]
    assert '"commission_due_sar":"34.50"' in sent["messages"][1]["content"]
    assert "driver_id" not in sent["messages"][1]["content"]


def test_tokens_do_not_cross_between_apps():
    assert _post("/api/support/driver/chat", "customer-token").status_code == 401
    assert _post("/api/support/chat", "driver-token").status_code == 401


def test_overlong_message_is_refused():
    assert _post("/api/support/driver/chat", "driver-token", "x" * 1001).status_code == 422


def test_driver_fallback_has_real_figures(monkeypatch):
    monkeypatch.setattr(httpx, "post", lambda *a, **k: httpx.Response(429, json={}))
    assert "362.50 SAR" in ai.generate_reply(CTX, "money?")["reply"]
    assert "34.50 ريال" in ai.generate_reply(CTX, "كم رصيدي؟")["reply"]
