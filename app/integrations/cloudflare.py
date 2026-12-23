"""Cloudflare Workers AI, free plan (10,000 neurons/day, resets 00:00 UTC).

Preferred over Gemini's free tier because Cloudflare does not train on what
is sent to it. JSON mode is not listed for this model, so the JSON shape is
requested in the prompt and parsed leniently.
"""

from __future__ import annotations

from app.core.config import settings
from app.integrations import openai_compat


def generate(system_prompt: str, contents: str) -> dict:
    return openai_compat.chat(
        f"https://api.cloudflare.com/client/v4/accounts/{settings.cloudflare_account_id}/ai/v1",
        settings.cloudflare_api_token,
        settings.cloudflare_model,
        system_prompt,
        contents,
        timeout=20,
        max_completion_tokens=1024,
    )
