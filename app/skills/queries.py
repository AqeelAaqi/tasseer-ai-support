"""support_get_* skills: the only way the AI layer ever touches Tasseer data.

Every value used here (status codes, columns, the driver-assignment logic) is
grounded in a direct read of api.ksatasseerltdapi.com's actual PHP model code
(application/models/Request_model.php, Payment_model.php), not assumed from
the original ManyChat concept note. See TODO_INTEGRATION.md for the two
points still flagged as genuinely ambiguous in that source code itself
(items are called out inline below too).
"""

from __future__ import annotations

import datetime as dt

from app.core.db import fetch_all, fetch_one
from app.skills.context import OrderSummary, SupportContext

# request_of_horses.status -> (english label, customer-facing explanation)
# Source: the app's own status_message CASE statement, Payment_model.php:744-815,
# cross-checked against every place `status` is written in Request_model.php.
STATUS_LABELS: dict[int | None, tuple[str, str]] = {
    None: (
        "Not yet accepted",
        "Your transport request hasn't been accepted by a driver yet. "
        "It's visible to eligible drivers and we'll notify you as soon as one accepts.",
    ),
    0: (
        "Pending (driver assigned)",
        "A driver has accepted your transport request. The trip hasn't started yet — "
        "we'll update you once the driver confirms pickup.",
    ),
    1: (
        "Completed",
        "Your transport request has been completed and payment has been settled. "
        "Thank you for using TASSEER!",
    ),
    2: (
        "Cancelled by you",
        "This request was cancelled by you.",
    ),
    3: (
        "Cancelled by driver",
        "The driver who had accepted this request cancelled after accepting. "
        "We're sorry for the inconvenience — you're welcome to submit a new request.",
    ),
    4: (
        "Delivered, payment pending",
        "The driver has completed the trip. We're just waiting on payment to be "
        "finalized before this request is marked complete.",
    ),
    5: (
        "In progress",
        "Your horse has been picked up (pickup was verified) and the trip is currently "
        "under way to the delivery location.",
    ),
}

# Same codes, worded for the driver ("you" would otherwise mean the customer).
DRIVER_STATUS_LABELS: dict[int | None, str] = {
    None: "Not yet accepted",
    0: "Accepted by you, trip not started",
    1: "Completed and paid",
    2: "Cancelled by the customer",
    3: "Cancelled by you",
    4: "Trip ended, waiting for the customer's payment",
    5: "Trip in progress",
}

# payments.payment_status, on the row where pay_to_id != 1 (i.e. the customer's
# payment for the ride, not the internal driver-commission row).
# Source: Hayperpay.php:107-131, Request_model.php:1550.
PAYMENT_STATUS_LABELS: dict[int, str] = {
    0: "pending",
    1: "paid",
    4: "declined",
}


# MySQL column names are case-insensitive, so request_ID and request_Id in the
# PHP code are one column. Aliased so the result attribute name is certain.
# users.name is a legacy latin1 column that shows Arabic as "?", ar_users is UTF-8.
_ORDER_SELECT = """
    SELECT r.id, r.request_ID AS order_ref, r.status, r.accepted_by, r.otp_is_verified,
           r.created_at, r.end_date, r.pickup_date, r.total_payable_amount,
           COALESCE(NULLIF(au.name, ''), u.name) AS driver_name,
           p.payment_status, p.payment_method, p.paid_amount
    FROM request_of_horses r
    LEFT JOIN vehicles v ON v.id = r.accepted_by
    LEFT JOIN users u ON u.id = v.user_id
    LEFT JOIN ar_users au ON au.user_id = v.user_id
    LEFT JOIN payments p ON p.id = (
        SELECT MAX(ps.id) FROM payments ps WHERE ps.request_id = r.id AND ps.pay_to_id != 1
    )
"""


def _get_active_request(customer_id: int):
    # "Active" mirrors the app's own get_my_request(): anything except
    # status 1 (completed) or 2 (customer-cancelled) counts as current. A NULL
    # status is a request no driver has accepted yet, and NOT IN skips NULLs.
    # NOTE: this deliberately also matches status=3 (driver-cancelled) -
    # that's the existing app's real behavior, not a bug we're introducing.
    return fetch_one(
        _ORDER_SELECT
        + """
        WHERE r.user_id = :customer_id
          AND (r.status IS NULL OR r.status NOT IN (1, 2))
          AND r.is_active = 1
        ORDER BY r.created_at DESC
        LIMIT 1
        """,
        {"customer_id": customer_id},
    )


def _get_recent_requests(customer_id: int):
    return fetch_all(
        _ORDER_SELECT + " WHERE r.user_id = :customer_id ORDER BY r.created_at DESC LIMIT 5",
        {"customer_id": customer_id},
    )


def _money(value) -> str | None:
    return None if value in (None, "") else f"{float(value):.2f}"


def _date(value) -> str | None:
    return None if value is None else str(value)


def _payment_label(row) -> str | None:
    if row.payment_status is None:
        return None
    return PAYMENT_STATUS_LABELS.get(int(row.payment_status), "unknown")


def _code(value) -> int | None:
    # The status columns may come back as strings depending on their column type.
    return None if value is None else int(value)


def _status(row) -> tuple[str, str]:
    return STATUS_LABELS.get(_code(row.status), ("Unknown", "We don't have a clear status for this request right now."))


def _summary(row, *, for_driver: bool = False) -> OrderSummary:
    return OrderSummary(
        order_id=row.order_ref,
        status=(DRIVER_STATUS_LABELS.get(_code(row.status), "Unknown") if for_driver else _status(row)[0]),
        created_at=_date(row.created_at),
        pickup_date=_date(row.pickup_date),
        driver_name=None if for_driver else row.driver_name,
        amount_sar=_money(row.paid_amount),
        payment_status=_payment_label(row),
        payment_method=row.payment_method,
    )


def support_get_customer_context(customer_id: int) -> SupportContext:
    customer = fetch_one(
        "SELECT u.id, COALESCE(NULLIF(au.name, ''), u.name) AS name "
        "FROM users u LEFT JOIN ar_users au ON au.user_id = u.id WHERE u.id = :id LIMIT 1",
        {"id": customer_id},
    )
    if customer is None:
        raise ValueError(f"No such customer_id={customer_id}")

    recent = _get_recent_requests(customer_id)
    # Fall back to the latest one for "what happened with my last order".
    row = _get_active_request(customer_id) or (recent[0] if recent else None)

    if row is None:
        return SupportContext(
            customer_id=customer.id,
            customer_name=customer.name,
            has_active_order=False,
        )

    label, explanation = _status(row)

    # Driver assignment and acceptance are the SAME event in this system
    # (accept_request() sets accepted_by and status=0 together) - there is no
    # "assigned but not yet accepted" state to distinguish, unlike the
    # original concept note assumed. See TODO_INTEGRATION.md #2.
    driver_assigned = row.accepted_by is not None
    driver_accepted = True if driver_assigned else None

    last_update = row.end_date or row.created_at
    last_update_iso = last_update.isoformat() if isinstance(last_update, dt.datetime) else None

    return SupportContext(
        customer_id=customer.id,
        customer_name=customer.name,
        has_active_order=True,
        order_id=row.order_ref,
        service_type="horse_transport",
        status_code=_code(row.status),
        status_label=label,
        status_explanation=explanation,
        driver_assigned=driver_assigned,
        driver_accepted=driver_accepted,
        driver_name=row.driver_name,
        pickup_confirmed=bool(int(row.otp_is_verified)) if row.otp_is_verified is not None else None,
        delivered=_code(row.status) in (1, 4),
        payment_status_label=_payment_label(row),
        payment_method=row.payment_method,
        payment_amount_sar=_money(row.paid_amount),
        quoted_fare_sar=_money(row.total_payable_amount),
        recent_orders=[_summary(r) for r in recent],
        last_update_at=last_update_iso,
    )


def resolve_support_context(customer_id: int) -> SupportContext:
    return support_get_customer_context(customer_id)
