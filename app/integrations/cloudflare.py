"""Cloudflare Workers AI, free plan (10,000 neurons/day, resets 00:00 UTC).

Preferred over Gemini's free tier because Cloudflare does not train on what
is sent to it. JSON mode is not listed for this model, so the JSON shape is
requested in the prompt and parsed leniently.
"""

from __future__ import annotations

import json

import httpx

from app.core.config import settings

_JSON_INSTRUCTION = (
    "\n\nAnswer with ONLY a JSON object, no code fence and no other text: "
    '{"reply": "<message to the customer>", "escalate": true or false}'
)


def _parse(content: str) -> dict:
    start, end = content.find("{"), content.rfind("}")
    if start == -1:
        # Plain prose instead of JSON is still a usable answer.
        return {"reply": content.strip(), "escalate": False}
    parsed = json.loads(content[start : end + 1])
    return {"reply": str(parsed["reply"]).strip(), "escalate": parsed.get("escalate") is True}


def generate(system_prompt: str, contents: str) -> dict:
    resp = httpx.post(
        f"https://api.cloudflare.com/client/v4/accounts/{settings.cloudflare_account_id}"
        "/ai/v1/chat/completions",
        headers={"Authorization": f"Bearer {settings.cloudflare_api_token}"},
        json={
            "model": settings.cloudflare_model,
            "messages": [
                {"role": "system", "content": system_prompt + _JSON_INSTRUCTION},
                {"role": "user", "content": contents},
            ],
            "max_completion_tokens": 1024,
            # Short restating task: reasoning would only burn the daily quota.
            "chat_template_kwargs": {"enable_thinking": False},
        },
        timeout=20,
    )
    if resp.is_error:
        # The body carries Cloudflare's own code, e.g. 3036 = daily quota used up.
        raise RuntimeError(f"Cloudflare AI HTTP {resp.status_code}: {resp.text[:300]}")
    return _parse(resp.json()["choices"][0]["message"]["content"] or "")
