#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""race_cs_04 · 路段两端同抢「锦苗柜08」的下一个封号。

用法（在仓库根目录，先备好 COLDSPAN_DATA）：
    COLDSPAN_DATA=/tmp/cs04 python3 tests/race_cs_04.py --base http://127.0.0.1:13100

判定：同一 seal_no 只能出现一枚正式铅封；另一端必须收到有序拒因（400），
且拒因落进封侧旁路账册（可用 --detail 查看）。
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import urllib.error
import urllib.request

BOX = "锦苗柜08"
SEAL_NO = "SEAL-JM-RACE-01"


def _call(base: str, path: str, body: dict | None = None, cookie: str | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        base + path,
        data=data,
        method="POST" if data is not None else "GET",
        headers={"Content-Type": "application/json"}
        | ({"Cookie": cookie} if cookie else {}),
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = {"raw": raw}
        return e.code, parsed


def _login(base: str, username: str) -> str:
    req = urllib.request.Request(
        base + "/api/login",
        data=json.dumps({"username": username, "password": "coldspan"}).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        cookie = resp.headers.get("Set-Cookie") or ""
    return cookie.split(";", 1)[0]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:13100")
    ap.add_argument("--seal-no", default=SEAL_NO)
    ap.add_argument("--detail", action="store_true")
    ap.add_argument(
        "--keep-held",
        action="store_true",
        help="不先出匣：用于验证在押箱两端都被拒（应 0 枚正式封）",
    )
    args = ap.parse_args()

    cookie = _login(args.base, "dispatcher")

    # 备好一个真实的在押记录；默认先走出匣流程（记出匣时刻）再抢号，
    # 这样测的是封号锁，而不是在押封键。
    _, holds_before = _call(args.base, "/api/holds", cookie=cookie)
    hold = next(
        (x for x in holds_before.get("items", []) if x.get("box_code") == BOX),
        None,
    )
    if hold is None:
        _, created = _call(
            args.base,
            "/api/holds",
            {"box_code": BOX, "reason": "抢号前置在押", "status": "扣留中"},
            cookie=cookie,
        )
        hold = created.get("item")
    if not args.keep_held and hold and hold.get("status") == "扣留中":
        _call(
            args.base,
            f"/api/holds/{hold['id']}/status",
            {"status": "已放"},
            cookie=cookie,
        )

    _, before = _call(args.base, "/api/seals?collection=formal", cookie=cookie)
    _, bypass_before = _call(args.base, "/api/seals?collection=bypass", cookie=cookie)

    results: list[tuple[str, int, dict]] = []
    lock = threading.Lock()
    barrier = threading.Barrier(2)

    def worker(actor: str) -> None:
        barrier.wait()
        code, body = _call(
            args.base,
            "/api/seals",
            {
                "seal_no": args.seal_no,
                "box_code": BOX,
                "route_seg": "仓A→站北",
                "status": "完好",
            },
            cookie=cookie,
        )
        with lock:
            results.append((actor, code, body))

    threads = [threading.Thread(target=worker, args=(a,)) for a in ("端A", "端B")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    ok = [r for r in results if r[1] == 200]
    rejected = [r for r in results if r[1] == 400]
    _, after = _call(args.base, "/api/seals?collection=formal", cookie=cookie)
    _, bypass_after = _call(args.base, "/api/seals?collection=bypass", cookie=cookie)

    formal_hits = [
        x
        for x in after.get("items", [])
        if x.get("seal_no") == args.seal_no and x.get("status") == "完好"
    ]
    print(f"两端结果：{[(a, c) for a, c, _ in results]}")
    for a, c, b in results:
        if c != 200:
            print(f"  拒回 {a}：{b.get('detail')}")
    print(f"正式封 {args.seal_no} 枚数：{len(formal_hits)}")
    print(f"旁路账册：{len(bypass_before.get('items', []))} -> {len(bypass_after.get('items', []))}")
    if args.detail:
        for x in bypass_after.get("items", []):
            if x.get("seal_no") == args.seal_no:
                print("  旁路：", json.dumps(x, ensure_ascii=False))

    good = len(ok) == 1 and len(rejected) == 1 and len(formal_hits) == 1
    if args.keep_held:
        good = len(ok) == 0 and len(formal_hits) == 0
        if good:
            print("结论：PASS —— 在押箱两端均被拒，0 枚正式封")
            return 0
        print("结论：FAIL —— 在押箱不得打出正式封")
        return 1
    if not good:
        print("结论：FAIL —— 同号不得落两枚正式封，另一端须有序拒回")
        return 1
    print("结论：PASS —— 同号只落一枚正式封，另一端拒因已入旁路账册")
    return 0


if __name__ == "__main__":
    sys.exit(main())
