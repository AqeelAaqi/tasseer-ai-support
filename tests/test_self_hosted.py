import httpx
import pytest

from app.core.config import settings
from app.integrations import ai
from tests.test_ai import CTX, _respond


@pytest.fixture(autouse=True)
def own_server(monkeypatch):
    monkeypatch.setattr(settings, "self_hosted_ai_url", "https://ai.example.test/v1/")
    monkeypatch.setattr(settings, "self_hosted_ai_key", "own-key")
    # Both set: our own model must win.
    monkeypatch.setattr(settings, "cloudflare_account_id", "acc")
    monkeypatch.setattr(settings, "cloudflare_api_token", "tok")


def test_own_model_is_used_first(monkeypatch):
    sent = _respond(monkeypatch, content='{"reply": "On the way", "escalate": false}')
    assert ai.generate_reply(CTX, "where?") == {"reply": "On the way", "escalate": False, "fallback": False}
    assert sent["url"] == "https://ai.example.test/v1/chat/completions"
    assert sent["headers"]["Authorization"] == "Bearer own-key"
    assert "987654" not in str(sent["json"])


def test_server_down_still_gives_order_status(monkeypatch):
    def down(*a, **k):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(httpx, "post", down)
    result = ai.generate_reply(CTX, "where?")
    assert result["fallback"] and "The trip is under way." in result["reply"]
