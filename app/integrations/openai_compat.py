"""Chat request in the OpenAI format, shared by Cloudflare and our own model server."""

from __future__ import annotations

import json

import httpx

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


def chat(
    base_url: str, token: str, model: str, system_prompt: str, contents: str, *, timeout: float, **extra
) -> dict:
    resp = httpx.post(
        f"{base_url.rstrip('/')}/chat/completions",
        headers={"Authorization": f"Bearer {token}"} if token else {},
        json={
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt + _JSON_INSTRUCTION},
                {"role": "user", "content": contents},
            ],
            # Short restating task: reasoning would only cost time and quota.
            "chat_template_kwargs": {"enable_thinking": False},
            **extra,
        },
        timeout=timeout,
    )
    if resp.is_error:
        # The body carries the provider's own code, e.g. Cloudflare 3036 = daily quota used up.
        raise RuntimeError(f"AI HTTP {resp.status_code}: {resp.text[:300]}")
    return _parse(resp.json()["choices"][0]["message"]["content"] or "")
