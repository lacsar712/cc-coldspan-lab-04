# -*- coding: utf-8 -*-
"""CS-F04 丙：封号锁（release_svc）——同一封号不得打成一枚以上正式封。

失败基线：两端同时抢一个封号，败者抛数据库完整性错而不是有序拒因；
没有封号占位锁，同号两轨可能各落一枚。
"""
from __future__ import annotations

import sys
import threading
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))

import pytest

import db
from seed import seed_data
from services import release_svc, seal_svc

BOX = "锦苗柜08"
SEAL_NO = "SEAL-JM-0920"


def _fresh(tmp_path):
    db.DATA_DIR = tmp_path
    db.DB_PATH = tmp_path / "coldspan.sqlite3"
    db.ensure_db()
    seed_data()


def _formal_count(seal_no: str) -> int:
    with db.connect() as conn:
        r = conn.execute(
            "SELECT COUNT(*) AS c FROM route_seal WHERE seal_no=? AND status='完好'",
            (seal_no,),
        ).fetchone()
    return int(r["c"])


def test_duplicate_seal_no_rejected_cleanly(tmp_path):
    _fresh(tmp_path)
    payload = {
        "seal_no": SEAL_NO,
        "box_code": BOX,
        "route_seg": "仓A→站北",
        "status": "完好",
    }
    first = seal_svc.create_item(dict(payload), "端A")
    assert first["seal_no"] == SEAL_NO
    with pytest.raises(ValueError) as ei:
        seal_svc.create_item(dict(payload), "端B")
    assert ("占用" in str(ei.value)) or ("重复" in str(ei.value))
    assert _formal_count(SEAL_NO) == 1, "同一封号不得出现两枚正式封"


def test_two_ends_race_one_formal_seal(tmp_path):
    _fresh(tmp_path)
    payload = {
        "seal_no": SEAL_NO,
        "box_code": BOX,
        "route_seg": "仓A→站北",
        "status": "完好",
    }
    barrier = threading.Barrier(2)
    results: list[str] = []
    lock = threading.Lock()

    def worker(actor: str) -> None:
        barrier.wait()
        try:
            seal_svc.create_item(dict(payload), actor)
            out = "ok"
        except ValueError as e:
            out = f"reject:{e}"
        except Exception as e:  # noqa: BLE001 - 失败测要求把原始异常也暴露出来
            out = f"ERR:{type(e).__name__}:{e}"
        with lock:
            results.append(out)

    threads = [threading.Thread(target=worker, args=(a,)) for a in ("端A", "端B")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sum(1 for r in results if r == "ok") == 1, results
    rejects = [r for r in results if r.startswith("reject:")]
    assert len(rejects) == 1, results
    assert ("占用" in rejects[0]) or ("重复" in rejects[0]), rejects
    assert _formal_count(SEAL_NO) == 1, "两端同抢一个封号，只能落一枚正式封"

    # release_svc 的封号锁必须留下唯一占位
    claim = release_svc.seal_no_claim(SEAL_NO)
    assert claim is not None
    assert claim["state"] == "占用"
    assert claim["box_code"] == BOX
