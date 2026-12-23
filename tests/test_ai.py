import httpx
import pytest

from app.api import chat as chat_api
from app.core.auth import SupportIdentity, verify_handoff_token
from app.core.config import settings
from app.integrations import ai
from app.main import app
from app.skills.context import SupportContext
from fastapi.testclient import TestClient

CTX = SupportContext(
    customer_id=987654, customer_name="Sara", has_active_order=True, order_id="TS-1",
    status_code=5, status_label="In progress", status_explanation="The trip is under way.",
)


@pytest.fixture(autouse=True)
def cloudflare_keys(monkeypatch):
    monkeypatch.setattr(settings, "cloudflare_account_id", "acc")
    monkeypatch.setattr(settings, "cloudflare_api_token", "tok")


def _respond(monkeypatch, status=200, content=None, body=None):
    sent = {}

    def fake_post(url, **kwargs):
        sent.update(url=url, **kwargs)
        return httpx.Response(status, json=body or {"choices": [{"message": {"content": content}}]})

    monkeypatch.setattr(httpx, "post", fake_post)
    return sent


@pytest.mark.parametrize("content", [
    '{"reply": "On the way", "escalate": false}',
    '```json\n{"reply": "On the way", "escalate": false}\n```',
    "On the way",
])
def test_reply_is_parsed(monkeypatch, content):
    sent = _respond(monkeypatch, content=content)
    assert ai.generate_reply(CTX, "where?") == {"reply": "On the way", "escalate": False, "fallback": False}
    assert "/accounts/acc/ai/v1/chat/completions" in sent["url"]
    assert "987654" not in str(sent["json"])


@pytest.mark.parametrize("kwargs", [
    {"status": 429, "body": {"errors": [{"code": 3036}]}},
    {"content": None},
    {"content": '{"reply": "cut of'},
])
def test_failure_still_gives_order_status(monkeypatch, kwargs):
    _respond(monkeypatch, **kwargs)
    result = ai.generate_reply(CTX, "where?")
    assert result["fallback"] and result["escalate"]
    assert "The trip is under way." in result["reply"]
    assert "الرحلة جارية" in ai.generate_reply(CTX, "أين طلبي؟")["reply"]


def test_gemini_without_key_falls_back(monkeypatch):
    monkeypatch.setattr(settings, "cloudflare_api_token", "")
    monkeypatch.setattr(settings, "gemini_api_key", "")
    assert ai.generate_reply(CTX, "where?")["fallback"]


def test_chat_endpoint_survives_quota_without_paging_team(monkeypatch):
    _respond(monkeypatch, status=429, body={"errors": [{"code": 3036}]})
    monkeypatch.setattr(chat_api, "resolve_support_context", lambda _id: CTX)
    monkeypatch.setattr(chat_api, "log_message", lambda *a, **k: None)

    async def must_not_run(*a, **k):
        raise AssertionError("team was paged")

    monkeypatch.setattr(chat_api, "notify_support_team", must_not_run)
    app.dependency_overrides[verify_handoff_token] = lambda: SupportIdentity(1, "Sara")
    try:
        resp = TestClient(app).post("/api/support/chat", json={"message": "where?"})
    finally:
        app.dependency_overrides.clear()
    assert resp.status_code == 200
    assert "The trip is under way." in resp.json()["reply"]
    assert resp.json()["whatsapp_link"].startswith("https://wa.me/")
