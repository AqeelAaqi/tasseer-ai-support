"""Runs the real SQL against a throwaway MySQL/MariaDB with the tables' shape.

Skipped unless TEST_DB_URL is set, e.g. mysql+pymysql://root@127.0.0.1/tasseer_test
NEVER point it at the live database: it drops and recreates tables.
"""

import os

import pytest
from sqlalchemy import create_engine, text

from app.core import db
from app.skills import driver
from app.skills.driver import resolve_driver_context
from app.skills.queries import resolve_support_context

URL = os.environ.get("TEST_DB_URL", "")
pytestmark = pytest.mark.skipif(not URL.endswith("_test"), reason="TEST_DB_URL not set to a *_test database")

SETUP = """
DROP TABLE IF EXISTS users, ar_users, vehicles, request_of_horses, payments, withdrawals;
CREATE TABLE users (id INT PRIMARY KEY, name VARCHAR(50));
CREATE TABLE ar_users (user_id INT, name VARCHAR(50)) CHARSET utf8mb4;
CREATE TABLE vehicles (id INT PRIMARY KEY, user_id INT);
CREATE TABLE request_of_horses (id INT PRIMARY KEY, request_Id VARCHAR(20), user_id INT, accepted_by INT,
  status VARCHAR(2), otp_is_verified INT, is_active INT DEFAULT 1, created_at DATETIME, end_date DATETIME,
  pickup_date DATE, total_payable_amount DOUBLE, tasseer_commission DOUBLE, tax DOUBLE);
CREATE TABLE payments (id INT PRIMARY KEY AUTO_INCREMENT, request_id INT, pay_by_id INT, pay_to_id INT,
  payment_status INT, payment_method VARCHAR(10), paid_amount DOUBLE, commission_status INT DEFAULT 0,
  commission_is_approved INT DEFAULT 0, created_at DATETIME);
CREATE TABLE withdrawals (id INT PRIMARY KEY, withdrawal_ID VARCHAR(20), user_id INT, paid_amount DOUBLE,
  status INT, created_at DATETIME);
INSERT INTO users VALUES (10,'Sara'),(20,'???'),(21,'Other'),(11,'New');
INSERT INTO ar_users VALUES (20,'خالد');
INSERT INTO vehicles VALUES (7,20),(8,21);
INSERT INTO request_of_horses VALUES
  (1,'REQ1',10,7,'1',1,1,NOW() - INTERVAL 3 DAY,NOW(),CURDATE(),500,50,7.5),
  (2,'REQ2',10,7,'1',1,1,NOW() - INTERVAL 2 DAY,NOW(),CURDATE(),300,30,4.5),
  (3,'REQ3',10,7,'5',1,1,NOW() - INTERVAL 1 DAY,NULL,CURDATE(),200,20,3),
  (4,'REQ4',11,NULL,NULL,0,1,NOW(),NULL,CURDATE(),NULL,NULL,NULL),
  (5,'REQ5',99,8,'1',1,1,NOW(),NOW(),CURDATE(),900,90,10);
INSERT INTO payments (request_id,pay_by_id,pay_to_id,payment_status,payment_method,paid_amount,commission_status,commission_is_approved,created_at) VALUES
  (1,10,20,1,'CARD',520,0,0,NOW()),
  (1,20,1,1,'WALLET',50,1,1,NOW()),
  (2,10,20,1,'CASH',300,0,0,DATE_FORMAT(NOW() - INTERVAL 1 MONTH,'%Y-%m-05')),
  (5,99,21,1,'CARD',900,0,0,NOW());
INSERT INTO withdrawals VALUES (1,'WD1',20,100,0,NOW()),(2,'WD2',21,999,1,NOW());
"""


@pytest.fixture(autouse=True)
def database(monkeypatch):
    engine = create_engine(URL + "?charset=utf8mb4")
    with engine.begin() as conn:
        for statement in filter(str.strip, SETUP.split(";")):
            conn.exec_driver_sql(statement.replace("%", "%%"))
    monkeypatch.setattr(db, "_engine", engine)
    monkeypatch.setattr(driver, "_get_wallet", lambda token: {"wallet_amount": "362.50"})


def test_customer_sees_amounts_driver_and_history():
    ctx = resolve_support_context(10)
    assert (ctx.order_id, ctx.status_code, ctx.driver_name) == ("REQ3", 5, "خالد")
    assert (ctx.quoted_fare_sar, ctx.payment_amount_sar) == ("200.00", None)
    assert [o.order_id for o in ctx.recent_orders] == ["REQ3", "REQ2", "REQ1"]
    # The commission row (pay_to_id = 1) must never pass for the customer's payment.
    assert (ctx.recent_orders[2].amount_sar, ctx.recent_orders[2].payment_status) == ("520.00", "paid")


def test_customer_with_unaccepted_request():
    ctx = resolve_support_context(11)
    assert (ctx.order_id, ctx.status_code, ctx.driver_assigned) == ("REQ4", None, False)


def test_driver_jobs_and_money():
    ctx = resolve_driver_context(20, "خالد", "tok")
    assert ctx.current_job.order_id == "REQ3"
    assert [j.order_id for j in ctx.recent_jobs] == ["REQ3", "REQ2", "REQ1"]
    assert (ctx.completed_jobs_total, ctx.completed_jobs_this_month) == (2, 1)
    assert (ctx.earnings.received_this_month_sar, ctx.earnings.received_last_month_sar) == ("520.00", "300.00")
    assert ctx.earnings.wallet_available_to_withdraw_sar == "362.50"
    # REQ1's commission was settled from the wallet, the cash trip REQ2 still owes.
    assert (ctx.commission_due_sar, ctx.commission_due_order_ids) == ("34.50", ["REQ2"])
    assert [w["id"] for w in ctx.recent_withdrawals] == ["WD1"]


def test_new_driver_without_vehicle_or_trips():
    ctx = resolve_driver_context(12, "New", "tok")
    assert (ctx.current_job, ctx.recent_jobs, ctx.commission_due_sar) == (None, [], "0.00")
    assert ctx.earnings.received_this_month_sar == "0.00"
