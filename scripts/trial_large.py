#!/usr/bin/env python3
"""试印页大纸实测脚本（标准库 urllib，走真实 HTTP API）。

复现题目要求的完整操作链：
  1. Docker Compose / gunicorn 起好试印页后，新建 64×64 大纸；
  2. 一连串等分减半折把板收到 2×2、每格 1024 层（厚叠层），
     其中包含不等分折法；
  3. 在厚叠层栈顶盖印，并用新增的 /api/stack/layers 自底向上枚举，
     核对栈顶身份 / 面 / 方向映射，以及全板 4096 个原纸格恰好各出现一次；
  4. 按历史列表「退到此道前」的语义一次跳退 6 道，回到 16×16 中途状态；
  5. 换一种折法（不等分 h k=3 bottom）再折，逐格枚举核对层总数不变；
  6. 再盖一枚印，然后全部跳退到 64×64，核对两枚印记都留在原纸面。

用法：
    python3 scripts/trial_large.py [BASE_URL]   # 默认 http://127.0.0.1:8000
"""

import json
import sys
import time
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"

failures = []


def check(name, cond, extra=""):
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f"  :: {extra}" if extra else ""))
    if not cond:
        failures.append(name)


def call(method, path, payload=None, timeout=60):
    url = BASE + path
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            dt = (time.perf_counter() - t0) * 1000
            try:
                return resp.status, json.loads(raw), dt
            except json.JSONDecodeError:
                return resp.status, {"raw": raw}, dt
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(body), (time.perf_counter() - t0) * 1000
        except json.JSONDecodeError:
            return exc.code, {"raw": body}, 0.0


def main() -> int:
    status, health, _ = call("GET", "/api/health")
    check("健康检查 200", status == 200 and health.get("ok"), str(health)[:120])
    check("上限已放宽到 64", health.get("max_grid") == 64, f"max_grid={health.get('max_grid')}")

    status, created, dt = call("POST", "/api/session", {"rows": 64, "cols": 64})
    check("新建 64×64 会话", status == 200 and created.get("ok"), f"{dt:.0f}ms")
    sid = created.get("sid")
    state = created["state"]
    check("初始板 64×64 / 4096 格",
          (state["board"]["w"], state["board"]["h"]) == (64, 64)
          and len(state["board"]["cells"]) == 4096)

    # 等分减半序列：10 道折到 2×2，每格 1024 层
    sequence = [
        ("h", 32, "top"),  # 64×64 -> 64×32  深度2
        ("v", 32, "left"), # 64×32 -> 32×32  深度4
        ("h", 16, "top"),  # 32×32 -> 32×16  深度8
        ("v", 16, "left"), # 32×16 -> 16×16  深度16
        ("h", 8, "top"),   # 16×16 -> 16×8   深度32
        ("v", 8, "left"),  # 16×8  -> 8×8    深度64
        ("h", 4, "top"),   # 8×8   -> 8×4    深度128
        ("v", 4, "left"),  # 8×4   -> 4×4    深度256
        ("h", 2, "top"),   # 4×4   -> 4×2    深度512
        ("v", 2, "left"),  # 4×2   -> 2×2    深度1024
    ]
    state = None
    for i, (axis, k, side) in enumerate(sequence, 1):
        status, resp, dt = call("POST", "/api/fold",
                                {"sid": sid, "axis": axis, "k": k, "side": side})
        ok = status == 200 and resp.get("ok")
        st = resp.get("state", {})
        bw, bh = st.get("board", {}).get("w"), st.get("board", {}).get("h")
        depths = [c["depth"] for c in st.get("board", {}).get("cells", [])]
        expect_depth = 2 ** i
        check(f"第 {i:2d} 道折 {axis} k={k} {side} -> 板 {bw}×{bh}",
              ok and dt < 5000,
              f"HTTP {status} {dt:.1f}ms，深度集合={sorted(set(depths))[:4]}…"
              if ok else str(resp)[:200])
        state = st
    check("十道折后板为 2×2 且每格 1024 层",
          (state["board"]["w"], state["board"]["h"]) == (2, 2)
          and all(c["depth"] == 1024 for c in state["board"]["cells"]),
          str([c["depth"] for c in state["board"]["cells"]]))

    # 盖印：在 (0,0) 叠放格盖朝屏幕上方的箭头
    status, stamp_resp, dt = call("POST", "/api/stamp",
                                  {"sid": sid, "x": 0, "y": 0, "dir": [0, -1]})
    check("厚叠层盖印成功", status == 200 and stamp_resp.get("ok"),
          f"{dt:.1f}ms stamp={json.dumps(stamp_resp.get('stamp', {}), ensure_ascii=False)[:220]}")
    stamp = stamp_resp["stamp"]

    # 枚举 (0,0) 栈：栈顶必须与盖印定位一致，方向映射必须自洽
    status, layers_resp, _ = call("GET", f"/api/stack/layers?sid={sid}&x=0&y=0")
    layers = layers_resp.get("layers", [])
    check("枚举接口返回 1024 层", status == 200 and layers_resp.get("depth") == 1024
          and len(layers) == 1024, f"HTTP {status}")
    top_layer = layers[-1]
    check("枚举栈顶 == 盖印目标层",
          top_layer["c"] == stamp["paper_cell"]["c"]
          and top_layer["r"] == stamp["paper_cell"]["r"]
          and top_layer["face"] == stamp["face"],
          f"top={top_layer['c']},{top_layer['r']},{top_layer['face']} "
          f"stamp={stamp['paper_cell']},{stamp['face']}")
    mapped = [top_layer["mx"] * stamp["board_dir"][0],
              top_layer["my"] * stamp["board_dir"][1]]
    check("栈顶方向映射与盖印材料方向一致", mapped == stamp["material_dir"],
          f"mapped={mapped} material_dir={stamp['material_dir']} sign=({top_layer['mx']},{top_layer['my']})")
    # 栈底也可取到（按层号/枚举），且全部层字段合法
    check("栈底层身份为原纸 (0,?) 之一且符号合法",
          layers[0]["index"] == 0 and layers[0]["mx"] in (-1, 1) and layers[0]["my"] in (-1, 1))

    # 全板 4 格枚举：4096 个原纸格必须各出现恰好一次
    origins = []
    total = 0
    for y in range(2):
        for x in range(2):
            _, lr, _ = call("GET", f"/api/stack/layers?sid={sid}&x={x}&y={y}")
            for L in lr["layers"]:
                origins.append((L["c"], L["r"]))
            total += lr["depth"]
    check("全板枚举层总数=4096", total == 4096, f"total={total}")
    check("64×64 每个原纸格恰好出现一次",
          sorted(origins) == sorted((c, r) for r in range(64) for c in range(64)))

    # 历史跳退：跳到第 5 道折之前（= 退回 6 道），应回到 16×16、剩 4 道折痕
    status, undo_resp, _ = call("POST", "/api/undo", {"sid": sid, "steps": 6})
    st = undo_resp.get("state", {})
    check("历史跳退 6 道回到 16×16 中途状态",
          status == 200 and undo_resp.get("undone") == 6
          and (st["board"]["w"], st["board"]["h"]) == (16, 16)
          and st["fold_count"] == 4,
          f"undone={undo_resp.get('undone')} board={st.get('board', {}).get('w')}x"
          f"{st.get('board', {}).get('h')} folds={st.get('fold_count')}")
    check("跳退后印记仍在（1 枚）", st.get("mark_count") == 1)
    depths_sum = sum(c["depth"] for c in st["board"]["cells"])
    check("跳退后各格深度之和仍为 4096", depths_sum == 4096, f"sum={depths_sum}")

    # 退到中途换折法：在 16×16 上改走不等分横折 h k=3 bottom（下侧 13 行上翻）
    status, fold2, dt = call("POST", "/api/fold",
                             {"sid": sid, "axis": "h", "k": 3, "side": "bottom"})
    st2 = fold2.get("state", {})
    bw2, bh2 = st2.get("board", {}).get("w"), st2.get("board", {}).get("h")
    check("中途换折法（不等分 h k=3 bottom）-> 板 16×13",
          status == 200 and fold2.get("ok") and (bw2, bh2) == (16, 13),
          f"HTTP {status} {dt:.1f}ms board={bw2}x{bh2}")
    depths_sum2 = sum(c["depth"] for c in st2["board"]["cells"])
    check("换折后深度之和仍为 4096（每层状态准确）", depths_sum2 == 4096,
          f"sum={depths_sum2}")
    # 逐格枚举新板所有 208 个栈，层数总和与原纸格数一致
    enum_total = 0
    enum_ok = True
    for y in range(bh2):
        for x in range(bw2):
            _, lr, _ = call("GET", f"/api/stack/layers?sid={sid}&x={x}&y={y}")
            if not lr.get("ok"):
                enum_ok = False
                break
            enum_total += lr["depth"]
        if not enum_ok:
            break
    check("换折后逐格枚举 208 个栈全部成功且总层=4096",
          enum_ok and enum_total == 4096, f"enum_total={enum_total}")

    # 再盖一枚（方向向右），然后全部跳退
    status, stamp2, _ = call("POST", "/api/stamp",
                             {"sid": sid, "x": 0, "y": 0, "dir": [1, 0]})
    check("换折后再盖印成功（共 2 枚）",
          status == 200 and stamp2.get("ok") and stamp2["state"]["mark_count"] == 2,
          json.dumps(stamp2.get("stamp", {}), ensure_ascii=False)[:180])

    status, undo_all, _ = call("POST", "/api/undo", {"sid": sid, "steps": 100})
    final = undo_all.get("state", {})
    check("全部跳退回 64×64 平铺、无折痕",
          status == 200 and (final["board"]["w"], final["board"]["h"]) == (64, 64)
          and final["fold_count"] == 0,
          f"board={final.get('board', {}).get('w')}x{final.get('board', {}).get('h')}")
    check("两枚印记全部留在原纸面", final.get("mark_count") == 2)
    arrow_front = sum(len(c["arrows"]) for c in final["unfolded"]["front"]["cells"])
    arrow_back = sum(len(c["arrows"]) for c in final["unfolded"]["back"]["cells"])
    check("展开正/反视图共能核对到 2 枚箭头", arrow_front + arrow_back == 2,
          f"front={arrow_front} back={arrow_back}")

    # 错误路径与新上限
    status, bad65, _ = call("POST", "/api/session", {"rows": 65, "cols": 4})
    check("65 格被拒绝（400）", status == 400 and not bad65.get("ok"), bad65.get("error", ""))
    status, badfold, _ = call("POST", "/api/fold",
                              {"sid": sid, "axis": "h", "k": 99, "side": "top"})
    check("非法缝位返回 400", status == 400 and not badfold.get("ok"), badfold.get("error", ""))
    status, page, _ = call("GET", "/")
    page_html = page.get("raw", "") if isinstance(page, dict) else ""
    check("试印页 HTML 含 64 上限与 app.js",
          status == 200 and 'max="64"' in page_html and "/static/js/app.js" in page_html,
          f"{len(page_html)} 字节")

    print()
    if failures:
        print("TRIAL RESULT: FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("TRIAL RESULT: PASS —— 64×64 大纸十折到 2×2/1024 层、盖印、枚举核对、"
          "跳退 6 道、中途换折法、再盖印、全退展开全部符合预期")
    return 0


if __name__ == "__main__":
    sys.exit(main())
