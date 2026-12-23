from fastapi import APIRouter, Depends
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from app.core.auth import SupportIdentity, verify_driver_token, verify_handoff_token
from app.core.logging_store import log_message
from app.integrations.ai import generate_reply
from app.integrations.whatsapp import build_customer_deeplink, notify_support_team
from app.skills.context import DriverContext, SupportContext
from app.skills.driver import resolve_driver_context
from app.skills.queries import resolve_support_context

# resolve_support_context (sync MySQL query) and generate_reply (sync AI
# call) both do blocking I/O - run them off the event loop so one slow chat
# doesn't stall every other request this instance is handling.

router = APIRouter()


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=1000)  # caps what one message can cost


class ChatResponse(BaseModel):
    reply: str
    escalated: bool
    whatsapp_link: str | None = None


class EscalateRequest(BaseModel):
    reason: str = "User requested a human representative."


class EscalateResponse(BaseModel):
    whatsapp_link: str


async def _answer(ctx: SupportContext | DriverContext, user_id: int, role: str, message: str) -> ChatResponse:
    snapshot = ctx.model_dump()
    log_message(user_id, ctx.order_id, role, message, snapshot)

    result = await run_in_threadpool(generate_reply, ctx, message)
    escalated = result["escalate"]

    whatsapp_link = None
    if escalated:
        whatsapp_link = build_customer_deeplink(ctx, reason="AI could not fully resolve the question")
        # An AI outage hits every message, so it must not page the team each time.
        if not result["fallback"]:
            await notify_support_team(ctx, reason="AI-detected escalation", ai_explanation=result["reply"])

    log_message(user_id, ctx.order_id, "assistant", result["reply"], snapshot, escalated)
    return ChatResponse(reply=result["reply"], escalated=escalated, whatsapp_link=whatsapp_link)


async def _hand_over(ctx: SupportContext | DriverContext, user_id: int, role: str, reason: str) -> EscalateResponse:
    link = build_customer_deeplink(ctx, reason=reason)
    await notify_support_team(ctx, reason=reason, ai_explanation="(direct request, no AI turn)")
    log_message(user_id, ctx.order_id, role, f"[escalate] {reason}", ctx.model_dump(), True)
    return EscalateResponse(whatsapp_link=link)


@router.post("/chat", response_model=ChatResponse)
async def chat(body: ChatRequest, identity: SupportIdentity = Depends(verify_handoff_token)) -> ChatResponse:
    ctx = await run_in_threadpool(resolve_support_context, identity.user_id)
    return await _answer(ctx, identity.user_id, "customer", body.message)


@router.post("/escalate", response_model=EscalateResponse)
async def escalate(
    body: EscalateRequest, identity: SupportIdentity = Depends(verify_handoff_token)
) -> EscalateResponse:
    ctx = await run_in_threadpool(resolve_support_context, identity.user_id)
    return await _hand_over(ctx, identity.user_id, "customer", body.reason)


@router.post("/driver/chat", response_model=ChatResponse)
async def driver_chat(body: ChatRequest, identity: SupportIdentity = Depends(verify_driver_token)) -> ChatResponse:
    ctx = await run_in_threadpool(resolve_driver_context, identity.user_id, identity.name, identity.token)
    return await _answer(ctx, identity.user_id, "driver", body.message)


@router.post("/driver/escalate", response_model=EscalateResponse)
async def driver_escalate(
    body: EscalateRequest, identity: SupportIdentity = Depends(verify_driver_token)
) -> EscalateResponse:
    ctx = await run_in_threadpool(resolve_driver_context, identity.user_id, identity.name, identity.token)
    return await _hand_over(ctx, identity.user_id, "driver", body.reason)
