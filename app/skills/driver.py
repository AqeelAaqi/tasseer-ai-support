"""Driver side of support_get_*: jobs, earnings, commission and withdrawals.

Job and commission rules mirror driver_side_request_get(), driver_delivery_history()
and get_driver_commission_status() in the main API's PHP models. Wallet figures are
read from the main API itself instead of repeating its formula here.
"""

from __future__ import annotations

import logging

import httpx

from app.core.config import settings
from app.core.db import fetch_all, fetch_one
from app.skills.context import DriverContext, DriverEarnings
from app.skills.queries import _ORDER_SELECT, _code, _date, _money, _summary

logger = logging.getLogger(__name__)

WITHDRAWAL_STATUS_LABELS = {0: "pending", 1: "paid"}


def _get_wallet(token: str) -> dict:
    try:
        resp = httpx.get(
            f"{settings.tasseer_api_base_url.rstrip('/')}/api/wallet/get-amount",
            headers={"Authorization": token},
            timeout=8,
        )
        return resp.json().get("data") or {}
    except (httpx.HTTPError, ValueError, AttributeError):
        logger.warning("Wallet endpoint did not answer, leaving wallet figures out")
        return {}


def resolve_driver_context(driver_id: int, name: str, token: str) -> DriverContext:
    params = {"driver_id": driver_id}

    # Like the app: one vehicle per driver, and jobs point at the vehicle.
    vehicle = fetch_one("SELECT id FROM vehicles WHERE user_id = :driver_id LIMIT 1", params)
    jobs = []
    current = None
    if vehicle is not None:
        by_vehicle = {"vehicle_id": vehicle.id}
        jobs = fetch_all(
            _ORDER_SELECT + " WHERE r.accepted_by = :vehicle_id AND r.status IS NOT NULL"
            " ORDER BY r.created_at DESC LIMIT 5",
            by_vehicle,
        )
        current = fetch_one(
            _ORDER_SELECT + " WHERE r.accepted_by = :vehicle_id AND r.status IN (0, 5)"
            " ORDER BY r.created_at DESC LIMIT 1",
            by_vehicle,
        )

    totals = fetch_one(
        """
        SELECT COUNT(*) AS jobs_total,
               COALESCE(SUM(created_at >= m.this_month), 0) AS jobs_month,
               COALESCE(SUM(CASE WHEN created_at >= m.this_month THEN paid_amount END), 0) AS this_month,
               COALESCE(SUM(CASE WHEN created_at >= m.last_month AND created_at < m.this_month
                                 THEN paid_amount END), 0) AS last_month
        FROM payments
        CROSS JOIN (
            SELECT CAST(DATE_FORMAT(CURDATE(), '%Y-%m-01') AS DATE) AS this_month,
                   CAST(DATE_FORMAT(CURDATE() - INTERVAL 1 MONTH, '%Y-%m-01') AS DATE) AS last_month
        ) m
        WHERE pay_to_id = :driver_id AND payment_status = 1
        """,
        params,
    )

    due = fetch_all(
        """
        SELECT r.request_ID AS order_ref,
               COALESCE(r.tasseer_commission, 0) + COALESCE(r.tax, 0) AS amount
        FROM payments p
        JOIN request_of_horses r ON r.id = p.request_id
        WHERE p.pay_to_id = :driver_id
          AND NOT EXISTS (
              SELECT 1 FROM payments c
              WHERE c.request_id = p.request_id AND c.pay_to_id = 1 AND c.pay_by_id = :driver_id
                AND c.payment_status = 1 AND c.commission_status = 1 AND c.commission_is_approved = 1
          )
        """,
        params,
    )

    withdrawals = fetch_all(
        """
        SELECT withdrawal_ID AS ref, paid_amount, status, created_at
        FROM withdrawals WHERE user_id = :driver_id ORDER BY id DESC LIMIT 3
        """,
        params,
    )

    wallet = _get_wallet(token)
    return DriverContext(
        driver_id=driver_id,
        driver_name=name,
        current_job=_summary(current, for_driver=True) if current else None,
        recent_jobs=[_summary(j, for_driver=True) for j in jobs],
        completed_jobs_total=int(totals.jobs_total),
        completed_jobs_this_month=int(totals.jobs_month),
        earnings=DriverEarnings(
            received_today_sar=wallet.get("today_earnings"),
            wallet_available_to_withdraw_sar=wallet.get("wallet_amount"),
            waiting_for_customer_payment_sar=wallet.get("total_pending_amount"),
            total_received_online_sar=wallet.get("total_online_received"),
            total_received_cash_sar=wallet.get("total_cash_received"),
            total_commission_paid_sar=wallet.get("tasseer_commission"),
            total_withdrawn_sar=wallet.get("total_withdrawal"),
            received_this_month_sar=_money(totals.this_month),
            received_last_month_sar=_money(totals.last_month),
        ),
        commission_due_sar=_money(sum(float(d.amount) for d in due)),
        commission_due_order_ids=[d.order_ref for d in due if d.order_ref][:5],
        recent_withdrawals=[
            {
                "id": w.ref,
                "amount_sar": _money(w.paid_amount),
                "status": WITHDRAWAL_STATUS_LABELS.get(_code(w.status), "unknown"),
                "requested_at": _date(w.created_at),
            }
            for w in withdrawals
        ],
    )
