"""一键演示剧本：4×4 纸 → 横折 → 竖折（4 层叠印）→ 盖箭头 → 逐道退折。

``execute`` 既被 Flask 的 ``/api/demo`` 调用，也被命令行脚本复用，
保证网页演示与实测脚本走的是同一条引擎路径。
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from .engine import PaperSession


DEMO_ROWS = 4
DEMO_COLS = 4
DEMO_STAMP_CELL: Tuple[int, int] = (0, 0)
DEMO_STAMP_DIR: Tuple[int, int] = (0, -1)  # 叠放视图中朝屏幕上方


def board_summary(session: PaperSession) -> Dict:
    w = len(session.board[0])
    h = len(session.board)
    depths = [len(stack) for row in session.board for stack in row]
    top_info = []
    for y, row in enumerate(session.board):
        for x, stack in enumerate(row):
            top = stack[-1]
            top_info.append(
                {"x": x, "y": y, "depth": len(stack),
                 "top": f"原纸({top.oc + 1},{top.orow + 1}) {top.face}面",
                 "sign": [top.mx, top.my]}
            )
    return {"w": w, "h": h, "depths": depths, "cells": top_info}


def execute(session: Optional[PaperSession] = None) -> Tuple[PaperSession, List[Dict]]:
    """执行完整演示，返回会话与逐步轨迹（每步带完整 state 快照）。"""
    own = session is None
    if own:
        session = PaperSession(DEMO_ROWS, DEMO_COLS)
    assert session is not None

    trace: List[Dict] = []

    def frame(step: int, action: str, detail: str, extra: Optional[Dict] = None) -> None:
        item: Dict = {
            "step": step,
            "action": action,
            "detail": detail,
            "board": board_summary(session),
            "state": session.payload(),
            "mark_count": session.mark_count(),
        }
        if extra:
            item.update(extra)
        trace.append(item)

    frame(
        0,
        "新建 4×4 原纸",
        "正面朝上，原纸上边在第 1 行一侧；共 16 个原始格。",
    )

    rec1 = session.fold("h", 2, "top")
    session.assert_invariants()
    frame(
        1,
        "第一道折：横缝（第 2/3 行之间），上半 2 行向下翻面",
        f"板变为 {rec1.to_w}×{rec1.to_h}；上半各层倒序后叠到下半上方，每格 2 层，"
        "被翻层朝上的面由正面变为反面。",
    )

    rec2 = session.fold("v", 2, "left")
    session.assert_invariants()
    frame(
        2,
        "第二道折：竖缝（第 2/3 列之间），左侧 2 列向右翻面",
        f"板变为 {rec2.to_w}×{rec2.to_h}；左侧含已有多层的纸包整体倒序叠到右侧，"
        "折叠区每格共 4 层（16 格 ÷ 4 个板格）。",
    )

    sx, sy = DEMO_STAMP_CELL
    stamp_info = session.stamp(sx, sy, *DEMO_STAMP_DIR)
    session.assert_invariants()
    frame(
        3,
        f"盖印：在叠放格 ({sx + 1},{sy + 1}) 盖朝屏幕上方的箭头",
        "只盖最上层朝上的一面；箭头方向已按该层当前朝向换算回原纸材料坐标，"
        f"印记落在原纸第 {stamp_info['paper_cell']['r'] + 1} 行、"
        f"第 {stamp_info['paper_cell']['c'] + 1} 列的 "
        f"{'正面' if stamp_info['face'] == 'F' else '反面'}。",
        {"stamp": stamp_info},
    )

    n1 = session.undo(1)
    session.assert_invariants()
    frame(
        4,
        f"逐道退折：退回最近一道竖折（退 {n1} 道）",
        "板恢复为横折后的 2×4 叠放；箭头仍在原纸同一格的同一面上，随层回到横折状态。",
    )

    n2 = session.undo(1)
    session.assert_invariants()
    final_state = session.payload()
    frame(
        5,
        f"逐道退折：再退回第一道横折（退 {n2} 道），纸张完全展开",
        "恢复 4×4 平铺、正面朝上；印记不随退折消失。"
        "切换到『展开·反面』并按原纸上边朝上归正，即可核对箭头所在面与朝向。",
        {"final_unfolded": final_state["unfolded"]},
    )

    return session, trace
