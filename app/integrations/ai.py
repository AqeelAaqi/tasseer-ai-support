"""Single entry point for AI replies: picks the provider, and never fails.

If the provider errors (free quota used up, timeout, bad output), the customer
still gets their real order status from the database plus the WhatsApp handoff.
"""

from __future__ import annotations

import logging
import re

from app.core.config import settings
from app.integrations import cloudflare, gemini
from app.integrations.prompt import SYSTEM_PROMPT
from app.skills.context import SupportContext

logger = logging.getLogger(__name__)

# Arabic counterparts of STATUS_LABELS explanations in app/skills/queries.py.
_STATUS_AR: dict[int | None, str] = {
    None: "لم يقبل أي سائق طلب النقل الخاص بك بعد. سنقوم بإشعارك فور قبوله.",
    0: "قبل أحد السائقين طلب النقل الخاص بك، ولم تبدأ الرحلة بعد.",
    1: "اكتمل طلب النقل الخاص بك وتمت تسوية الدفع. شكرًا لاستخدامك تيسير!",
    2: "تم إلغاء هذا الطلب من قبلك.",
    3: "ألغى السائق هذا الطلب بعد قبوله. نعتذر عن الإزعاج، ويمكنك تقديم طلب جديد.",
    4: "أكمل السائق الرحلة، ونحن بانتظار إتمام الدفع.",
    5: "تم استلام خيلك والرحلة جارية الآن إلى موقع التسليم.",
}


def _fallback_reply(ctx: SupportContext, customer_message: str) -> str:
    if re.search(r"[\u0600-\u06FF]", customer_message):
        status = _STATUS_AR.get(ctx.status_code, "") if ctx.has_active_order else "لا يوجد لديك طلب نقل حاليًا."
        return f"{status} لمزيد من المساعدة، تواصل مع فريق الدعم عبر واتساب.".strip()
    status = (ctx.status_explanation or "") if ctx.has_active_order else "You have no transport request yet."
    return f"{status} For anything else, please contact our support team on WhatsApp.".strip()


def generate_reply(ctx: SupportContext, customer_message: str) -> dict:
    """Returns {"reply", "escalate", "fallback"}."""
    # Internal ids and raw status codes are no use to the model.
    context_json = ctx.model_dump_json(indent=2, exclude={"customer_id", "status_code"})
    contents = f"CUSTOMER_CONTEXT:\n{context_json}\n\nCUSTOMER MESSAGE:\n{customer_message}"
    provider = cloudflare if settings.cloudflare_account_id and settings.cloudflare_api_token else gemini

    try:
        result = provider.generate(SYSTEM_PROMPT, contents)
        if not result["reply"]:
            raise ValueError("empty reply")
        return {**result, "fallback": False}
    except Exception:
        logger.exception("AI provider %s failed, sending status-only reply", provider.__name__)
        return {"reply": _fallback_reply(ctx, customer_message), "escalate": True, "fallback": True}
