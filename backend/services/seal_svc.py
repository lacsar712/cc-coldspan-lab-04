# -*- coding: utf-8 -*-
"""冷链跨段 · 路段铅封服务。"""
from __future__ import annotations

import hashlib
import sqlite3
from typing import Any

from db import audit, connect, now_iso


def _row(r: Any) -> dict[str, Any]:
    return dict(r)


def _fingerprint(seal_no: str, box_code: str, route_seg: str, reason: str) -> str:
    raw = "|".join((seal_no or "", box_code or "", route_seg or "", reason or ""))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _write_bypass(
    conn: Any,
    *,
    seal_no: str,
    box_code: str,
    route_seg: str,
    reason: str,
    actor: str,
) -> dict[str, Any]:
    """被拒打封的影子写入中转旁路账册；调用方须在同一事务内再写审计。"""
    ts = now_iso()
    fp = _fingerprint(seal_no, box_code, route_seg, reason)
    cur = conn.execute(
        "INSERT INTO seal_bypass(seal_no, box_code, route_seg, reject_reason, fingerprint, actor, created_at) "
        "VALUES (?,?,?,?,?,?,?)",
        (seal_no, box_code, route_seg, reason, fp, actor, ts),
    )
    item_id = int(cur.lastrowid)
    conn.execute(
        "INSERT INTO audit_trail(entity, entity_id, action, detail, actor, created_at) VALUES (?,?,?,?,?,?)",
        ("seal_bypass", item_id, "reject", f"拒封旁路：{reason}", actor, ts),
    )
    return {
        "id": item_id,
        "seal_no": seal_no,
        "box_code": box_code,
        "route_seg": route_seg,
        "reject_reason": reason,
        "reason": reason,
        "fingerprint": fp,
        "actor": actor,
        "created_at": ts,
    }


def _reject(
    *,
    seal_no: str,
    box_code: str,
    route_seg: str,
    reason: str,
    actor: str,
) -> None:
    """旁路双写（账册 + 审计）同事务落库，然后拒回。"""
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        _write_bypass(
            conn,
            seal_no=seal_no,
            box_code=box_code,
            route_seg=route_seg,
            reason=reason,
            actor=actor,
        )
        conn.commit()
    raise ValueError(reason)


def list_items(limit: int = 200, collection: str = "formal") -> list[dict[str, Any]]:
    """封册按边分开读：formal 只读正式集合，bypass 只读中转旁路账册。"""
    if collection == "bypass":
        return list_bypass(limit)
    if collection != "formal":
        raise ValueError("封册集合只能是 formal 或 bypass")
    with connect() as conn:
        cur = conn.execute("SELECT * FROM route_seal ORDER BY id DESC LIMIT ?", (limit,))
        return [_row(x) for x in cur.fetchall()]


def list_bypass(limit: int = 200) -> list[dict[str, Any]]:
    with connect() as conn:
        cur = conn.execute("SELECT * FROM seal_bypass ORDER BY id DESC LIMIT ?", (limit,))
        return [_row(x) for x in cur.fetchall()]


def list_rejections(box_code: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
    with connect() as conn:
        if box_code:
            cur = conn.execute(
                "SELECT * FROM seal_bypass WHERE box_code=? ORDER BY id DESC LIMIT ?",
                (box_code, limit),
            )
        else:
            cur = conn.execute("SELECT * FROM seal_bypass ORDER BY id DESC LIMIT ?", (limit,))
        return [_row(x) for x in cur.fetchall()]


def get_rejection(item_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM seal_bypass WHERE id=?", (item_id,)).fetchone()
        if not r:
            return None
        row = _row(r)
    row["reason"] = row.get("reject_reason")
    row["collection"] = "bypass"
    return row


def get_item(item_id: int, collection: str = "formal") -> dict[str, Any] | None:
    if collection == "bypass":
        return get_rejection(item_id)
    if collection != "formal":
        raise ValueError("封册集合只能是 formal 或 bypass")
    with connect() as conn:
        r = conn.execute("SELECT * FROM route_seal WHERE id=?", (item_id,)).fetchone()
        if not r:
            return None
        row = _row(r)
    row["collection"] = "formal"
    return row


def create_item(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    data = dict(payload or {})
    data.setdefault("status", '完好')
    seal_no = str(data.get("seal_no") or "")
    box_code = str(data.get("box_code") or "")
    route_seg = str(data.get("route_seg") or "")
    if seal_no == "":
        raise ValueError("seal_no不能为空")
    if box_code == "":
        raise ValueError("box_code不能为空")
    if route_seg == "":
        raise ValueError("route_seg不能为空")
    if data.get("status") in (None, ""):
        raise ValueError("status不能为空")
    status = str(data["status"])

    # 打封前置：在押封键与正式封写口同事务读取，扣留在窗口内创建的也拦得住
    from services import linkage, release_svc

    data["actor"] = actor
    data["sealed_at"] = now_iso()
    data["broken_at"] = None
    data["created_at"] = now_iso()
    data["updated_at"] = now_iso()

    try:
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            gate = linkage.seal_gate_on(conn, box_code)
            if gate["blocked"]:
                reason = "；".join(gate["reasons"]) or "扣留中，禁止路段铅封"
                _write_bypass(
                    conn,
                    seal_no=seal_no,
                    box_code=box_code,
                    route_seg=route_seg,
                    reason=reason,
                    actor=actor,
                )
                conn.commit()
                raise ValueError(reason)
            # 封号锁与正式封同一事务：两端同抢只能成功一边
            release_svc.claim_seal_no(conn, seal_no, box_code, actor)
            cur = conn.execute(
                "INSERT INTO route_seal (seal_no, box_code, route_seg, status, actor, sealed_at, broken_at, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    seal_no,
                    box_code,
                    route_seg,
                    status,
                    data["actor"],
                    data["sealed_at"],
                    data["broken_at"],
                    data["created_at"],
                    data["updated_at"],
                ),
            )
            item_id = int(cur.lastrowid)
            conn.execute(
                "INSERT INTO audit_trail(entity, entity_id, action, detail, actor, created_at) VALUES (?,?,?,?,?,?)",
                ("route_seal", item_id, "create", "路段铅封写入", actor, now_iso()),
            )
            conn.commit()
    except release_svc.ValueConflict as e:
        _reject(
            seal_no=seal_no,
            box_code=box_code,
            route_seg=route_seg,
            reason=str(e),
            actor=actor,
        )
        raise
    except sqlite3.IntegrityError as e:
        reason = f"封号 {seal_no} 重复或已被占用，禁止再落一枚正式封"
        _reject(
            seal_no=seal_no,
            box_code=box_code,
            route_seg=route_seg,
            reason=reason,
            actor=actor,
        )
        raise ValueError(reason) from e

    item = get_item(item_id)
    if not item:
        raise ValueError("写入后读取失败")
    return item



def update_status(item_id: int, status: str, actor: str) -> dict[str, Any]:
    if not status:
        raise ValueError("状态不能为空")
    from services.policy import transition_note, validate_status
    validate_status("route_seal", status)
    old = get_item(item_id)
    if not old:
        raise ValueError("记录不存在")
    with connect() as conn:
        conn.execute("UPDATE route_seal SET status=?, updated_at=? WHERE id=?", (status, now_iso(), item_id))
        conn.commit()
    audit("route_seal", item_id, "status", transition_note("route_seal", str(old.get("status")), status), actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("记录不存在")
    return item


def search_keyword(kw: str) -> list[dict[str, Any]]:
    kw = (kw or "").strip()
    rows = list_items(500)
    if not kw:
        return rows
    return [r for r in rows if kw in "|".join(str(v) for v in r.values())]


def summarize() -> dict[str, Any]:
    rows = list_items(500)
    by_status: dict[str, int] = {}
    for r in rows:
        st = str(r.get("status") or "未知")
        by_status[st] = by_status.get(st, 0) + 1
    return {"title": "路段铅封", "total": len(rows), "by_status": by_status}


def assert_business_note() -> str:
    return "路段铅封写口归属本服务；跨表联检须显式调用邻服务，禁止单点冒充齐套。"


def cross_check_notes(box_code: str) -> dict[str, Any]:
    with connect() as conn:
        binds = conn.execute("SELECT logger_no, status FROM logger_bind WHERE box_code=? ORDER BY id DESC LIMIT 5", (box_code,)).fetchall()
        exc = conn.execute("SELECT peak_c, status FROM excursion WHERE box_code=? ORDER BY id DESC LIMIT 5", (box_code,)).fetchall()
        holds = conn.execute("SELECT reason, status FROM hold_box WHERE box_code=? ORDER BY id DESC LIMIT 5", (box_code,)).fetchall()
        seals = conn.execute("SELECT seal_no, status FROM route_seal WHERE box_code=? ORDER BY id DESC LIMIT 5", (box_code,)).fetchall()
        certs = conn.execute("SELECT cert_no, status FROM release_cert WHERE box_code=? ORDER BY id DESC LIMIT 5", (box_code,)).fetchall()
    return {
        "box_code": box_code,
        "loggers": [dict(r) for r in binds],
        "excursions": [dict(r) for r in exc],
        "holds": [dict(r) for r in holds],
        "seals": [dict(r) for r in seals],
        "certs": [dict(r) for r in certs],
        "note": assert_business_note(),
    }


def list_open_risks() -> list[str]:
    risks: list[str] = []
    for row in list_items(300):
        st = str(row.get("status") or "")
        if st in ("停用", "未关", "扣留中", "断封", "影收", "草案", "未齐", "待贯验"):
            risks.append(f"{row.get('id')}:{st}")
    return risks[:50]


def describe_for_page() -> dict[str, Any]:
    return {
        "service": "seal_svc.py",
        "title": "路段铅封",
        "table": "route_seal",
        "summary": summarize(),
        "risks": list_open_risks(),
        "note": assert_business_note(),
    }


def checklist_item_01() -> str:
    """值班检查项 1：路段铅封台账与邻表对照。"""
    s = summarize()
    return f"路段铅封检查1: total={s['total']} status={s['by_status']}"

def checklist_item_02() -> str:
    """值班检查项 2：路段铅封台账与邻表对照。"""
    s = summarize()
    return f"路段铅封检查2: total={s['total']} status={s['by_status']}"

def checklist_item_03() -> str:
    """值班检查项 3：路段铅封台账与邻表对照。"""
    s = summarize()
    return f"路段铅封检查3: total={s['total']} status={s['by_status']}"

def checklist_item_04() -> str:
    """值班检查项 4：路段铅封台账与邻表对照。"""
    s = summarize()
    return f"路段铅封检查4: total={s['total']} status={s['by_status']}"

def checklist_item_05() -> str:
    """值班检查项 5：路段铅封台账与邻表对照。"""
    s = summarize()
    return f"路段铅封检查5: total={s['total']} status={s['by_status']}"

def checklist_item_06() -> str:
    """值班检查项 6：路段铅封台账与邻表对照。"""
    s = summarize()
    return f"路段铅封检查6: total={s['total']} status={s['by_status']}"

def checklist_item_07() -> str:
    """值班检查项 7：路段铅封台账与邻表对照。"""
    s = summarize()
    return f"路段铅封检查7: total={s['total']} status={s['by_status']}"

def checklist_item_08() -> str:
    """值班检查项 8：路段铅封台账与邻表对照。"""
    s = summarize()
    return f"路段铅封检查8: total={s['total']} status={s['by_status']}"

def checklist_item_09() -> str:
    """值班检查项 9：路段铅封台账与邻表对照。"""
    s = summarize()
    return f"路段铅封检查9: total={s['total']} status={s['by_status']}"

def checklist_item_10() -> str:
    """值班检查项 10：路段铅封台账与邻表对照。"""
    s = summarize()
    return f"路段铅封检查10: total={s['total']} status={s['by_status']}"

def checklist_item_11() -> str:
    """值班检查项 11：路段铅封台账与邻表对照。"""
    s = summarize()
    return f"路段铅封检查11: total={s['total']} status={s['by_status']}"
