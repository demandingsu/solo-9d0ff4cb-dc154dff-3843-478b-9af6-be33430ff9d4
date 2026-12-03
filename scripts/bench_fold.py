#!/usr/bin/env python3
"""改造前后对比基准：相同当前板尺寸、不同叠层厚度的纸样。

纸样设计
--------
对 n×n 原纸（n = 8/16/32/64）执行**完全相同**的等分减半折序列
（横折减半到底、再竖折减半到底），到达相同的 2×2 叠放板；
每格叠层厚度 D = n²/4 = 16/64/256/1024，板尺寸相同而厚度差 64 倍。

每个纸样分别用：
* ``paperproof.engine_legacy.PaperSession`` —— 改造前物化栈实现
  （每折 deepcopy 整板 + 克隆/翻转全部层，带 work 计数器）；
* ``paperproof.engine.PaperSession``        —— 改造后惰性栈表达式实现
  （折一道只建板格粒度节点，不构造/复制 Layer）。

测量内容
--------
1. 几何折叠工作量：在已到达的 2×2 厚板上**再折一道** h k=1 top（→2×1），
   统计折一次的耗时中位数、复制/翻转的 Layer 数、快照复制的层数、
   新建栈表达式节点数；
2. 取层用时：栈顶 ``top()/[-1]``、按层号取中间层 ``layer_at(D//2)/[D//2]``、
   自底向上全枚举的单次耗时；
3. 正确性：两引擎在同一序列上逐格逐层状态签名必须完全一致（差分核对）。

用法：
    PYTHONPATH=/workspace python3 scripts/bench_fold.py
    PYTHONPATH=/workspace python3 scripts/bench_fold.py --json docs/bench_fold_results.json
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from typing import Dict, List, Tuple

sys.path.insert(0, "/workspace")

from paperproof import engine as new_engine  # noqa: E402
from paperproof import engine_legacy as legacy_engine  # noqa: E402

SIZES = (8, 16, 32, 64)
TARGET = 2
FOLD_REPEATS = 21
TOP_ITERS = 100_000
INDEX_ITERS = 50_000
ENUM_REPEATS = 7


def halve_to_target(session, target: int = TARGET) -> None:
    """等分减半：横折把行数减到 target，再竖折把列数减到 target。"""
    h = len(session.board)
    while h > target:
        session.fold("h", h // 2, "top")
        h = len(session.board)
    w = len(session.board[0])
    while w > target:
        session.fold("v", w // 2, "left")
        w = len(session.board[0])


def signature(session) -> List:
    out = []
    for y, row in enumerate(session.board):
        for x, stack in enumerate(row):
            layers = [(L.oc, L.orow, L.face, L.mx, L.my) for L in stack]
            out.append(((x, y), len(stack), layers))
    return out


def time_call(fn, iters: int) -> float:
    sink = 0
    t0 = time.perf_counter()
    for _ in range(iters):
        sink += fn().oc
    dt = time.perf_counter() - t0
    assert sink >= 0
    return dt / iters * 1e9  # ns / op


def median_enum_ms(stack) -> Tuple[float, int, int]:
    times = []
    checksum = 0
    count = 0
    for _ in range(ENUM_REPEATS):
        t0 = time.perf_counter()
        layers = list(stack)
        times.append((time.perf_counter() - t0) * 1000)
        count = len(layers)
        for L in layers:
            checksum = (checksum * 131 + L.oc * 17 + L.orow * 31
                        + (1 if L.face == "B" else 0) * 7
                        + (1 if L.mx < 0 else 0) * 3
                        + (1 if L.my < 0 else 0)) & 0xFFFFFFFF
    return statistics.median(times), count, checksum


class NewMeter:
    """统计新引擎折叠中新建的栈表达式节点数（给 Stack 节点构造打补丁）。

    不在取层路径上打补丁：Layer 构造计数只在单次被测折叠期间临时安装，
    因此取层用时反映未插桩的生产引擎。
    """

    def __init__(self) -> None:
        self.nodes = {"LeafStack": 0, "ConcatStack": 0, "FlipStack": 0}
        meter = self

        for cls, name in (
            (new_engine.LeafStack, "LeafStack"),
            (new_engine.ConcatStack, "ConcatStack"),
            (new_engine.FlipStack, "FlipStack"),
        ):
            orig_init = cls.__init__

            def make_wrapper(orig, key):
                def wrapped(instance, *args, **kwargs):
                    meter.nodes[key] += 1
                    return orig(instance, *args, **kwargs)

                return wrapped

            cls.__init__ = make_wrapper(orig_init, name)

    def reset(self) -> None:
        for k in self.nodes:
            self.nodes[k] = 0

    def restore(self) -> None:
        # 进程即将结束；节点补丁无需还原（脚本退出即回收）。
        pass


def count_layers_during_fold(session, axis, k, side):
    """执行一次折叠并统计其中构造的 Layer 数（折叠路径应为 0）。"""
    counter = [0]
    orig_init = new_engine.Layer.__init__

    def counted_init(instance, *args, **kwargs):
        counter[0] += 1
        return orig_init(instance, *args, **kwargs)

    new_engine.Layer.__init__ = counted_init
    try:
        rec = session.fold(axis, k, side)
    finally:
        new_engine.Layer.__init__ = orig_init
    return rec, counter[0]


def bench_legacy(n: int) -> Dict:
    s = legacy_engine.PaperSession(n, n)
    t0 = time.perf_counter()
    halve_to_target(s)
    setup_ms = (time.perf_counter() - t0) * 1000
    assert (len(s.board), len(s.board[0])) == (TARGET, TARGET)
    depth = len(s.board[0][0])

    # 取层用时（厚板状态）
    stack = s.board[0][0]
    top_ns = time_call(lambda: stack[-1], TOP_ITERS)
    mid = depth // 2
    index_ns = time_call(lambda: stack[mid], INDEX_ITERS)
    enum_ms, enum_count, checksum = median_enum_ms(stack)

    # 关键的「厚栈上再折一道」：计时 + 工作量计数（含折前 deepcopy 快照）
    fold_ms = []
    work = None
    for r in range(FOLD_REPEATS):
        s.work.update({k: 0 for k in s.work})
        t0 = time.perf_counter()
        rec = s.fold("h", 1, "top")
        fold_ms.append((time.perf_counter() - t0) * 1000)
        if r == 0:
            work = dict(s.work)
            work["to"] = [rec.to_w, rec.to_h]
        s.undo(1)
    return {
        "engine": "legacy(物化栈)", "n": n, "board": [TARGET, TARGET], "depth": depth,
        "setup_ms": setup_ms, "fold_median_ms": statistics.median(fold_ms),
        "fold_min_ms": min(fold_ms),
        "work": work, "top_ns": top_ns, "index_ns": index_ns,
        "enum_median_ms": enum_ms, "enum_count": enum_count, "checksum": checksum,
    }


def bench_new(n: int, meter: NewMeter) -> Dict:
    s = new_engine.PaperSession(n, n)
    t0 = time.perf_counter()
    halve_to_target(s)
    setup_ms = (time.perf_counter() - t0) * 1000
    assert (len(s.board), len(s.board[0])) == (TARGET, TARGET)
    depth = s.board[0][0].depth

    stack = s.board[0][0]
    top_ns = time_call(lambda: stack.top(), TOP_ITERS)
    mid = depth // 2
    index_ns = time_call(lambda: stack.layer_at(mid), INDEX_ITERS)
    enum_ms, enum_count, checksum = median_enum_ms(stack)

    fold_ms = []
    nodes = None
    layer_inits = 0
    snapshot_refs = TARGET * TARGET
    work = None
    for r in range(FOLD_REPEATS):
        meter.reset()
        if r == 0:
            # 首次折叠：临时计数 Layer 构造（折叠路径应为 0；补丁在折叠后即撤）
            t0 = time.perf_counter()
            rec, layer_inits = count_layers_during_fold(s, "h", 1, "top")
            fold_ms.append((time.perf_counter() - t0) * 1000)
            nodes = dict(meter.nodes)
            assert layer_inits == 0, "新引擎折叠路径不得构造 Layer"
            work = {"board_cells": TARGET * TARGET, "layer_clones": 0,
                    "layer_flips": 0, "snapshot_layers": 0,
                    "snapshot_grid_refs": snapshot_refs,
                    "nodes_created": nodes, "layer_inits": layer_inits,
                    "to": [rec.to_w, rec.to_h]}
        else:
            t0 = time.perf_counter()
            rec = s.fold("h", 1, "top")
            fold_ms.append((time.perf_counter() - t0) * 1000)
        s.undo(1)
    return {
        "engine": "new(惰性栈)", "n": n, "board": [TARGET, TARGET], "depth": depth,
        "setup_ms": setup_ms, "fold_median_ms": statistics.median(fold_ms),
        "fold_min_ms": min(fold_ms),
        "work": work, "top_ns": top_ns, "index_ns": index_ns,
        "enum_median_ms": enum_ms, "enum_count": enum_count, "checksum": checksum,
    }


def verify_equivalence() -> List[str]:
    """同一折法序列下两引擎逐层签名必须一致（含 64×64 厚叠层）。"""
    notes = []
    for n in SIZES:
        a = legacy_engine.PaperSession(n, n)
        b = new_engine.PaperSession(n, n)
        halve_to_target(a)
        halve_to_target(b)
        sa, sb = signature(a), signature(b)
        if sa != sb:
            raise AssertionError(f"n={n} 两引擎折后逐层状态不一致")
        # 再做一次盖印 + 跳退 + 换折法后的差分
        a.stamp(0, 0, 0, -1)
        b.stamp(0, 0, 0, -1)
        a.undo(2)
        b.undo(2)
        H = len(b.board)
        if H >= 2:
            a.fold("h", 1, "bottom")
            b.fold("h", 1, "bottom")
        if len(b.board[0]) >= 2:
            a.fold("v", 1, "right")
            b.fold("v", 1, "right")
        if signature(a) != signature(b):
            raise AssertionError(f"n={n} 跳退换折后两引擎状态不一致")
        if marks_key(a) != marks_key(b):
            raise AssertionError(f"n={n} 印记不一致")
        notes.append(f"n={n:2d} 2×2/{n*n//4:5d}层 及跳退换折：逐层签名一致 ✓")
    return notes


def marks_key(s) -> Dict:
    return {k: [(m.dx, m.dy) for m in v] for k, v in s.marks.items()}


def fmt_table(rows: List[Dict]) -> str:
    lines = []
    lines.append("")
    lines.append("== 纸样：n×n 原纸等分减半到相同 2×2 板（厚度不同）；关键动作=再折一道 h k=1 top ==")
    header = (f"{'引擎':<14}{'n':>4}{'每格层':>8}{'折一道中位ms':>14}"
              f"{'复制Layer':>11}{'翻转Layer':>10}{'快照Layer':>10}{'新建节点':>9}")
    lines.append(header)
    lines.append("-" * len(header))
    for r in rows:
        w = r["work"]
        if r["engine"].startswith("legacy"):
            copied = w["layer_clones"] + w["snapshot_layers"]
            flipped = w["layer_flips"]
            snap = w["snapshot_layers"]
            nodes = "-"
        else:
            copied = w["layer_inits"]
            flipped = 0
            refs = w["snapshot_grid_refs"]
            snap = "网格" + str(refs) + "引用"
            nodes = sum(w["nodes_created"].values())
        lines.append(
            f"{r['engine']:<14}{r['n']:>4}{r['depth']:>8}"
            f"{r['fold_median_ms']:>14.3f}{copied:>11}{flipped:>10}"
            f"{str(snap):>10}{str(nodes):>9}"
        )

    lines.append("")
    lines.append("== 取层用时（在 2×2 厚板的 (0,0) 格栈上）==")
    header2 = (f"{'引擎':<14}{'n':>4}{'深度':>7}{'栈顶 ns/次':>13}"
               f"{'按层号取中 ns/次':>17}{'全枚举中位ms':>14}{'枚举层数':>10}{'校验和':>12}")
    lines.append(header2)
    lines.append("-" * len(header2))
    for r in rows:
        lines.append(
            f"{r['engine']:<14}{r['n']:>4}{r['depth']:>7}{r['top_ns']:>13.1f}"
            f"{r['index_ns']:>17.1f}{r['enum_median_ms']:>14.3f}"
            f"{r['enum_count']:>10}{r['checksum']:>12d}"
        )

    lines.append("")
    lines.append("== 改造前后折叠提速（同一纸样，折一道中位耗时）==")
    by = {(r["engine"], r["n"]): r for r in rows}
    for n in SIZES:
        old = by[("legacy(物化栈)", n)]
        new = by[("new(惰性栈)", n)]
        speedup = old["fold_median_ms"] / new["fold_median_ms"]
        old_copies = old["work"]["layer_clones"] + old["work"]["snapshot_layers"]
        lines.append(
            f"n={n:2d} D={old['depth']:5d}: {old['fold_median_ms']:8.3f} ms -> "
            f"{new['fold_median_ms']:7.3f} ms  ({speedup:6.1f}×)；"
            f"折路径 Layer 物化 {old_copies:5d} -> 0；"
            f"新引擎仅建 {sum(new['work']['nodes_created'].values())} 个栈节点 + "
            f"浅拷贝 {new['work']['snapshot_grid_refs']} 个网格引用"
        )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", default=None, help="把原始结果写入 JSON 文件")
    args = parser.parse_args()

    print("== 正确性差分核对（新惰性引擎 vs 改造前物化引擎）==")
    for note in verify_equivalence():
        print("  " + note)

    meter = NewMeter()
    rows: List[Dict] = []
    try:
        for n in SIZES:
            print(f"\n-- 测量 n={n}×{n} --", flush=True)
            rows.append(bench_legacy(n))
            rows.append(bench_new(n, meter))
    finally:
        meter.restore()

    report = fmt_table(rows)
    print(report)

    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump({"sizes": list(SIZES), "target": TARGET,
                       "fold_repeats": FOLD_REPEATS, "rows": rows},
                      fh, ensure_ascii=False, indent=2)
        print(f"\n原始结果已写入 {args.json}")
    print("\nBENCH PASS: 两引擎逐层状态一致；新引擎折叠路径零 Layer 复制。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
