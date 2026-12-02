# -*- coding: utf-8 -*-
"""CS-F04 甲：扣留中禁止正式铅封（seal_svc 打封写口）。

失败基线：在押箱仍能写入 route_seal，正式封数增加，且封侧读不到拒因。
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


def test_held_box_formal_seal_rejected(tmp_path):
    _fresh(tmp_path)
    held = hold_svc.create_item(
        {"box_code": BOX, "reason": "到件温区可疑", "status": "扣留中"},
        "dispatcher",
    )
    assert held["status"] == "扣留中"

    before = db.count_table("route_seal")
    with pytest.raises(ValueError) as ei:
        seal_svc.create_item(
            {
                "seal_no": "SEAL-JM-0901",
                "box_code": BOX,
                "route_seg": "仓A→站北",
                "status": "完好",
            },
            "dispatcher",
        )
    assert "扣留" in str(ei.value), "拒因须说明扣留中禁止施封"
    assert db.count_table("route_seal") == before, "扣留中禁止新增正式铅封"

    # 拒因必须能在封侧读到（旁路账册 → 封详情）
    rejects = seal_svc.list_rejections(box_code=BOX)
    assert rejects, "扣留中打封必须落旁路账册"
    detail = seal_svc.get_rejection(rejects[0]["id"])
    assert detail is not None
    assert "扣留" in detail["reason"], "封详情须能看到拒因"
    assert detail["fingerprint"], "旁路账册须留指纹"
    assert detail["box_code"] == BOX
    assert detail["seal_no"] == "SEAL-JM-0901"


def test_held_box_status_flip_does_not_unlock_seal(tmp_path):
    _fresh(tmp_path)
    held = hold_svc.create_item(
        {"box_code": BOX, "reason": "复核未结", "status": "扣留中"},
        "dispatcher",
    )
    # 只改状态不改释态灯，不得放行打封
    hold_svc.update_status(held["id"], "扣留中", "dispatcher")
    before = db.count_table("route_seal")
    with pytest.raises(ValueError):
        seal_svc.create_item(
            {
                "seal_no": "SEAL-JM-0902",
                "box_code": BOX,
                "route_seg": "仓A→站北",
                "status": "完好",
            },
            "dispatcher",
        )
    assert db.count_table("route_seal") == before
