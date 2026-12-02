# -*- coding: utf-8 -*-
"""CS-F04 乙：释态灯（hold_svc）不得把在押涂成已释。

失败基线：update_status 把扣留中改成已放却不记 released_at；
扣留页因此假显示已释，且随后还能打封。
"""
from __future__ import annotations

import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))

import pytest

import db
from seed import seed_data
from services import hold_svc, seal_svc

BOX = "锦苗柜08"


def _fresh(tmp_path):
    db.DATA_DIR = tmp_path
    db.DB_PATH = tmp_path / "coldspan.sqlite3"
    db.ensure_db()
    seed_data()


def test_genuine_release_records_released_at_then_seal_allowed(tmp_path):
    _fresh(tmp_path)
    held = hold_svc.create_item(
        {"box_code": BOX, "reason": "待复核", "status": "扣留中"},
        "dispatcher",
    )
    released = hold_svc.update_status(held["id"], "已放", "dispatcher")
    assert released["released_at"], "真正的已放必须记出匣时刻"

    lamp = hold_svc.release_lamp(held["id"])
    assert lamp["released"] is True
    assert lamp["held"] is False
    assert lamp["fake_release"] is False

    item = seal_svc.create_item(
        {
            "seal_no": "SEAL-JM-0910",
            "box_code": BOX,
            "route_seg": "仓A→站北",
            "status": "完好",
        },
        "dispatcher",
    )
    assert item["seal_no"] == "SEAL-JM-0910"
    assert item["status"] == "完好"


def test_fake_release_lamp_stays_red_and_blocks_seal(tmp_path):
    _fresh(tmp_path)
    held = hold_svc.create_item(
        {"box_code": BOX, "reason": "旧假释路径", "status": "扣留中"},
        "dispatcher",
    )
    # 模拟旧实现/旁路把在押涂成已放，却未记出匣时刻
    with db.connect() as conn:
        conn.execute(
            "UPDATE hold_box SET status='已放', released_at=NULL WHERE id=?",
            (held["id"],),
        )
        conn.commit()

    lamp = hold_svc.release_lamp(held["id"])
    assert lamp["fake_release"] is True, "未记出匣时刻的已放是假释"
    assert lamp["released"] is False
    assert lamp["held"] is True

    page_row = next(x for x in hold_svc.list_items() if x["id"] == held["id"])
    assert page_row["release_lamp"]["released"] is False, "扣留页不得假显示已释"
    assert page_row["release_lamp"]["held"] is True

    before = db.count_table("route_seal")
    with pytest.raises(ValueError) as ei:
        seal_svc.create_item(
            {
                "seal_no": "SEAL-JM-0911",
                "box_code": BOX,
                "route_seg": "仓A→站北",
                "status": "完好",
            },
            "dispatcher",
        )
    assert "扣留" in str(ei.value), "假释仍按在押拒封"
    assert db.count_table("route_seal") == before
    assert seal_svc.list_rejections(box_code=BOX), "假释打封须落旁路账册"
