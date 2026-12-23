"""Single entry point for AI replies: picks the provider, and never fails.

If the provider errors (free quota used up, timeout, bad output), the customer
still gets their real order status from the database plus the WhatsApp handoff.
"""

from __future__ import annotations

import logging
import re

from app.core.config import settings
from app.integrations import cloudflare, gemini, self_hosted
from app.integrations.prompt import CUSTOMER_PROMPT, DRIVER_PROMPT
from app.skills.context import DriverContext, SupportContext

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


def _is_arabic(text: str) -> bool:
    return bool(re.search(r"[\u0600-\u06FF]", text))


def _customer_fallback(ctx: SupportContext, arabic: bool) -> str:
    if arabic:
        return _STATUS_AR.get(ctx.status_code, "") if ctx.has_active_order else "لا يوجد لديك طلب نقل حاليًا."
    return (ctx.status_explanation or "") if ctx.has_active_order else "You have no transport request yet."


def _driver_fallback(ctx: DriverContext, arabic: bool) -> str:
    wallet = ctx.earnings.wallet_available_to_withdraw_sar
    due = ctx.commission_due_sar
    if arabic:
        parts = [f"رحلتك الحالية: {ctx.order_id}." if ctx.order_id else "ليس لديك رحلة حالية."]
        if wallet is not None:
            parts.append(f"الرصيد المتاح للسحب: {wallet} ريال.")
        parts.append(f"العمولة المستحقة: {due} ريال.")
    else:
        parts = [f"Your current job is {ctx.order_id}." if ctx.order_id else "You have no current job."]
        if wallet is not None:
            parts.append(f"Available to withdraw: {wallet} SAR.")
        parts.append(f"Commission due: {due} SAR.")
    return " ".join(parts)


def generate_reply(ctx: SupportContext | DriverContext, message: str) -> dict:
    """Returns {"reply", "escalate", "fallback"}."""
    is_driver = isinstance(ctx, DriverContext)
    role = "DRIVER" if is_driver else "CUSTOMER"
    # Internal ids and raw status codes are no use to the model. Unknown fields
    # are dropped rather than sent as null, which also saves daily quota.
    context_json = ctx.model_dump_json(exclude={"customer_id", "driver_id", "status_code"}, exclude_none=True)
    contents = f"{role}_CONTEXT:\n{context_json}\n\n{role} MESSAGE:\n{message}"
    # Small models drift into Arabic when this only stands in the system prompt.
    contents += "\n\nReply in the same language as the message above."
    if settings.self_hosted_ai_url:
        provider = self_hosted
    elif settings.cloudflare_account_id and settings.cloudflare_api_token:
        provider = cloudflare
    else:
        provider = gemini

    try:
        result = provider.generate(DRIVER_PROMPT if is_driver else CUSTOMER_PROMPT, contents)
        if not result["reply"]:
            raise ValueError("empty reply")
        return {**result, "fallback": False}
    except Exception:
        logger.exception("AI provider %s failed, sending status-only reply", provider.__name__)
        arabic = _is_arabic(message)
        facts = _driver_fallback(ctx, arabic) if is_driver else _customer_fallback(ctx, arabic)
        contact = (
            "لمزيد من المساعدة، تواصل مع فريق الدعم عبر واتساب."
            if arabic
            else "For anything else, please contact our support team on WhatsApp."
        )
        return {"reply": f"{facts} {contact}".strip(), "escalate": True, "fallback": True}
