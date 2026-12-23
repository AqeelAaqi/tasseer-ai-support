"""SupportContext: the ONLY shape of operational data the LLM ever sees.

Populated by the support_get_* functions in this package, each a thin,
read-only query over the live Tasseer MySQL DB (`request_of_horses`,
`vehicles`, `users`, `payments`). The AI integration layer (app/integrations
/claude.py) is handed this object, never a raw DB connection.
"""

from __future__ import annotations

from pydantic import BaseModel


class OrderSummary(BaseModel):
    order_id: str | None = None
    status: str
    created_at: str | None = None
    pickup_date: str | None = None
    driver_name: str | None = None  # only filled for customers
    amount_sar: str | None = None
    payment_status: str | None = None
    payment_method: str | None = None


class SupportContext(BaseModel):
    customer_id: int
    customer_name: str

    has_active_order: bool
    order_id: str | None = None
    service_type: str | None = None  # e.g. "horse_transport"

    # Raw + human-facing status. `status_code` is kept for audit/logging only -
    # it must never be shown to the customer or sent to the LLM verbatim
    # without `status_label` explaining it, per TODO_INTEGRATION.md #1.
    status_code: int | None = None
    status_label: str | None = None
    status_explanation: str | None = None  # pre-written, reviewed customer-facing sentence

    # Assignment and acceptance are the SAME event in Tasseer's current system
    # (a driver "accepting" a request assigns it in one step) - there is no
    # "assigned but pending driver acceptance" state to distinguish, unlike
    # the original ManyChat concept note assumed. driver_accepted is only
    # ever True (when a driver holds the job) or None (no driver yet).
    driver_assigned: bool = False
    driver_accepted: bool | None = None
    driver_name: str | None = None

    pickup_confirmed: bool | None = None
    delivered: bool | None = None

    payment_status_label: str | None = None
    payment_method: str | None = None
    # What was charged. Only exists once the trip has ended.
    payment_amount_sar: str | None = None
    # Quoted fare, before any tip or additional amount.
    quoted_fare_sar: str | None = None

    recent_orders: list[OrderSummary] = []  # newest first, includes the one above

    last_update_at: str | None = None  # ISO 8601


class DriverEarnings(BaseModel):
    # First group comes from the main API's wallet endpoint, so the chat always
    # quotes the same figures as the app. None = the API didn't answer.
    received_today_sar: str | None = None
    wallet_available_to_withdraw_sar: str | None = None
    waiting_for_customer_payment_sar: str | None = None
    total_received_online_sar: str | None = None
    total_received_cash_sar: str | None = None
    total_commission_paid_sar: str | None = None
    total_withdrawn_sar: str | None = None

    # Customer payments received, before Tasseer commission and tax.
    received_this_month_sar: str
    received_last_month_sar: str


class DriverContext(BaseModel):
    driver_id: int
    driver_name: str

    current_job: OrderSummary | None = None
    recent_jobs: list[OrderSummary] = []  # newest first
    completed_jobs_total: int = 0
    completed_jobs_this_month: int = 0

    earnings: DriverEarnings

    # Unpaid Tasseer commission + tax. A driver who owes this can't accept new jobs.
    commission_due_sar: str = "0.00"
    commission_due_order_ids: list[str] = []

    recent_withdrawals: list[dict[str, str | None]] = []

    @property
    def order_id(self) -> str | None:
        return self.current_job.order_id if self.current_job else None
