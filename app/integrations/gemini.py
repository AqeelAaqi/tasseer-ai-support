"""Language understanding + response generation, backed by Gemini (free tier).

The model NEVER receives raw DB access. It only ever sees the structured
SupportContext this service already resolved from the database, and is
instructed to explain it in natural language - not to invent facts.

Uses Gemini's structured-output mode (response_mime_type + response_schema)
rather than just asking the model to "reply with JSON" in the prompt text -
this is enforced by the API itself, so parsing failures should be rare, but
the fallback below still exists in case a response ever comes back empty or
malformed.
"""

from __future__ import annotations

import json

from google import genai
from google.genai import types
from pydantic import BaseModel

from app.core.config import settings


class _ReplySchema(BaseModel):
    reply: str
    escalate: bool


def generate(system_prompt: str, contents: str) -> dict:
    # Built per call: genai.Client raises when no key is set, which must not
    # stop the service from starting on another provider.
    client = genai.Client(api_key=settings.gemini_api_key)
    response = client.models.generate_content(
        model=settings.gemini_model,
        contents=contents,
        config=types.GenerateContentConfig(
            system_instruction=system_prompt,
            max_output_tokens=1024,
            response_mime_type="application/json",
            response_schema=_ReplySchema,
            # This is a short, non-reasoning task (restate the given context
            # naturally) - without this, 3.x-series models spend a chunk of
            # max_output_tokens on internal reasoning before ever emitting
            # the JSON, which was truncating the actual reply to nothing.
            thinking_config=types.ThinkingConfig(thinking_budget=0),
        ),
    )

    try:
        parsed = json.loads(response.text)
        return {"reply": parsed["reply"], "escalate": bool(parsed.get("escalate", False))}
    except (json.JSONDecodeError, KeyError, TypeError):
        # Structured output should make this unreachable in practice, but fail
        # safe to a plain reply with no escalation guess rather than crash.
        return {"reply": (response.text or "").strip(), "escalate": False}
