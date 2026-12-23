"""Tasseer's own open-weight model, on a server we run (see README).

Works with any server that speaks the OpenAI format, e.g. llama.cpp's
llama-server or vLLM.
"""

from __future__ import annotations

from app.core.config import settings
from app.integrations import openai_compat

# Small models slip out of the JSON format now and then, so the server enforces it.
_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "support_reply",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {"reply": {"type": "string"}, "escalate": {"type": "boolean"}},
            "required": ["reply", "escalate"],
            "additionalProperties": False,
        },
    },
}


def generate(system_prompt: str, contents: str) -> dict:
    return openai_compat.chat(
        settings.self_hosted_ai_url,
        settings.self_hosted_ai_key,
        settings.self_hosted_ai_model,
        system_prompt,
        contents,
        # A CPU-only server is slow; the apps wait up to 100 s.
        timeout=60,
        max_tokens=512,
        temperature=0.2,
        response_format=_RESPONSE_FORMAT,
    )
