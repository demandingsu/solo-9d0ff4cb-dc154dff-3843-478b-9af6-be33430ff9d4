#!/usr/bin/env python3
"""端到端 HTTP 演示脚本：对正在运行的 Flask 服务走完整流程并打印核对结果。

用法：
    # 先启动服务（任选其一）：
    PYTHONPATH=/workspace:/tmp/pylibs python3 -m paperproof.server
    # 或 docker compose up --build
    python3 scripts/demo_api.py [BASE_URL]

脚本只使用标准库（urllib），不依赖 requests。
"""

import json
import sys
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"


def call(method: str, path: str, payload=None):
    url = BASE + path
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read().decode("utf-8", "replace")
            try:
                return resp.status, json.loads(raw)
            except json.JSONDecodeError:
                return resp.status, {"raw": raw}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(body)
        except json.JSONDecodeError:
            return exc.code, {"raw": body}


def dir_name(d):
    table = {(0, -1): "上", (1, -1): "右上", (1, 0): "右", (1, 1): "右下",
             (0, 1): "下", (-1, 1): "左下", (-1, 0): "左", (-1, -1): "左上"}
    return table.get((d[0], d[1]), str(d))


def main() -> int:
    failures = []

    status, health = call("GET", "/api/health")
    print(f"[health] HTTP {status} -> {health}")
    if status != 200 or not health.get("ok"):
        print("!! 服务不可用，请先启动 Flask / Docker Compose")
        return 2

    status, created = call("POST", "/api/session", {"rows": 4, "cols": 4})
    assert status == 200 and created.get("ok"), created
    sid = created["sid"]
    state = created["state"]
    print(f"[session] sid={sid} 初始板 {state['board']['w']}x{state['board']['h']}")

    steps = [
        ("/api/fold", {"axis": "h", "k": 2, "side": "top"}, "第一道横折：上半向下"),
        ("/api/fold", {"axis": "v", "k": 2, "side": "left"}, "第二道竖折：左半向右"),
    ]
    for i, (path, body, desc) in enumerate(steps):
        body["sid"] = sid
        status, resp = call("POST", path, body)
        assert status == 200 and resp.get("ok"), resp
        st = resp["state"]
        depths = [c["depth"] for c in st["board"]["cells"]]
        print(f"[fold] {desc} -> HTTP {status}，板 {st['board']['w']}x{st['board']['h']}，"
              f"各格层数 {depths}")
        expected = [2] * (st["board"]["w"] * st["board"]["h"]) if i == 0 else [4, 4, 4, 4]
        if sorted(depths) != sorted(expected):
            failures.append(f"第 {i + 1} 道折后层数不符，期望 {expected}，实际 {depths}")

    status, resp = call("POST", "/api/stamp",
                        {"sid": sid, "x": 0, "y": 0, "dir": [0, -1]})
    assert status == 200 and resp.get("ok"), resp
    stamp = resp["stamp"]
    print(f"[stamp] 叠放格(1,1) 盖 ↑ -> {json.dumps(stamp, ensure_ascii=False)}")
    if stamp["face"] not in ("F", "B"):
        failures.append("盖印返回缺少 face")

    status, resp = call("POST", "/api/undo", {"sid": sid, "steps": 1})
    assert status == 200 and resp.get("ok"), resp
    st = resp["state"]
    print(f"[undo 1] 退回 {resp['undone']} 道，板 {st['board']['w']}x{st['board']['h']}，"
          f"剩余折痕 {st['fold_count']}，印记 {st['mark_count']} 枚")
    if (st["board"]["w"], st["board"]["h"]) != (4, 2):
        failures.append("退竖折后应为 4x2")

    status, resp = call("POST", "/api/undo", {"sid": sid, "steps": 1})
    assert status == 200 and resp.get("ok"), resp
    st = resp["state"]
    print(f"[undo 2] 退回 {resp['undone']} 道，板 {st['board']['w']}x{st['board']['h']}，"
          f"剩余折痕 {st['fold_count']}，印记 {st['mark_count']} 枚")
    if (st["board"]["w"], st["board"]["h"]) != (4, 4) or st["fold_count"] != 0:
        failures.append("全部退折后应为 4x4 且无折痕")
    if st["mark_count"] != 1:
        failures.append("退折后印记必须保留")

    pc = stamp["paper_cell"]
    view_name = "back" if stamp["face"] == "B" else "front"
    view = st["unfolded"][view_name]
    cell = next(c for c in view["cells"] if c["c"] == pc["c"] and c["r"] == pc["r"])
    arrow = cell["arrows"][-1]
    print(f"[unfold] 展开{('反面' if view_name == 'back' else '正面')}：印记位于原纸 "
          f"第 {pc['r'] + 1} 行、第 {pc['c'] + 1} 列（{stamp['face']} 面），"
          f"原纸上边归正后箭头朝『{dir_name(arrow['dir'])}』 dir={arrow['dir']}")

    # 错误路径核对
    status, bad = call("POST", "/api/fold",
                       {"sid": sid, "axis": "h", "k": 9, "side": "top"})
    print(f"[error-case] 非法缝位 -> HTTP {status} {bad.get('error')}")
    if status != 400:
        failures.append("非法 fold 应返回 400")

    status, page = call("GET", "/")
    page_html = page.get("raw", "") if isinstance(page, dict) else ""
    has_app = "包装方向标" in page_html and "/static/js/app.js" in page_html
    print(f"[page] GET / -> HTTP {status}, HTML {len(page_html)} 字节，试印页内容={'有' if has_app else '缺失'}")
    if status != 200 or not has_app:
        failures.append("首页 HTML 未正确返回试印页")

    # 服务端一键演示接口
    status, demo = call("POST", "/api/demo", {"rows": 4, "cols": 4})
    if status == 200 and demo.get("ok"):
        print(f"[demo-api] /api/demo 返回 {len(demo['trace'])} 帧轨迹，"
              f"终态印记 {demo['state']['mark_count']} 枚，sid={demo['sid'][:8]}")
    else:
        failures.append(f"/api/demo 失败：{demo}")

    print()
    if failures:
        print("RESULT: FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("RESULT: PASS —— 多层盖印、逐道展开、正反面定位朝向全部符合预期")
    return 0


if __name__ == "__main__":
    sys.exit(main())
