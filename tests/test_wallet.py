# -*- coding: utf-8 -*-
"""额度账本回归测试：冻结 / 结算 / 退款 / 充值 的算术与幂等。

历史缺陷：settle_credits 曾把 actual 扣两次，导致每笔任务多扣一份实际消耗
（100 点冻结 80、实际 37，结算后只剩 26 而不是 63）。本文件锁定正确行为。
"""
from pathlib import Path

import pytest

from app.db import Database


@pytest.fixture()
def db(tmp_path: Path) -> Database:
    database = Database(tmp_path / "wallet.sqlite3")
    database.initialize()
    return database


def _job(database: Database, freeze: float = 80.0) -> dict:
    job = database.create_job("x", "http://example.com/v", "douyin")
    assert database.freeze_credits(freeze, job["id"]) is True
    database.update_job(job["id"], credit_frozen=freeze)
    return job


def test_settle_less_than_frozen_refunds_difference(db: Database) -> None:
    """实际消耗低于冻结额：退还差额，余额 = 初始 - 实际。"""
    start = db.get_wallet()["available"]
    job = _job(db, 80.0)
    db.settle_credits(80.0, 37.0, job["id"], {"case": "under"})
    wallet = db.get_wallet()
    assert wallet["available"] == pytest.approx(start - 37.0)
    assert wallet["frozen"] == pytest.approx(0.0)
    assert wallet["lifetime_spent"] == pytest.approx(37.0)


def test_settle_more_than_frozen_charges_overrun(db: Database) -> None:
    """实际消耗超过冻结额：从可用余额补扣，不出现负数。"""
    db.topup_credits(100.0, {"method": "test"})
    start = db.get_wallet()["available"]
    job = _job(db, 80.0)
    db.settle_credits(80.0, 100.0, job["id"], {"case": "over"})
    wallet = db.get_wallet()
    assert wallet["available"] == pytest.approx(start - 100.0)
    assert wallet["frozen"] == pytest.approx(0.0)


def test_settle_equal_to_frozen(db: Database) -> None:
    start = db.get_wallet()["available"]
    job = _job(db, 80.0)
    db.settle_credits(80.0, 80.0, job["id"], {})
    assert db.get_wallet()["available"] == pytest.approx(start - 80.0)


def test_refund_restores_full_amount(db: Database) -> None:
    start = db.get_wallet()["available"]
    job = _job(db, 80.0)
    db.refund_credits(80.0, job["id"], reason="failed")
    wallet = db.get_wallet()
    assert wallet["available"] == pytest.approx(start)
    assert wallet["frozen"] == pytest.approx(0.0)


def test_freeze_rejects_when_insufficient(db: Database) -> None:
    """余额不足时冻结必须失败，且不能产生任何扣减。"""
    start = db.get_wallet()["available"]
    job = db.create_job("x", "http://example.com/v", "douyin")
    assert db.freeze_credits(start + 1, job["id"]) is False
    wallet = db.get_wallet()
    assert wallet["available"] == pytest.approx(start)
    assert wallet["frozen"] == pytest.approx(0.0)


def test_multiple_jobs_accumulate_correctly(db: Database) -> None:
    start = db.get_wallet()["available"]
    for _ in range(2):
        job = _job(db, 30.0)
        db.settle_credits(30.0, 20.0, job["id"], {})
    wallet = db.get_wallet()
    assert wallet["available"] == pytest.approx(start - 40.0)
    assert wallet["lifetime_spent"] == pytest.approx(40.0)


def test_ledger_records_every_operation(db: Database) -> None:
    job = _job(db, 50.0)
    db.settle_credits(50.0, 30.0, job["id"], {})
    kinds = [row["kind"] for row in db.list_ledger(limit=10)]
    assert "freeze" in kinds
    assert "settle" in kinds
