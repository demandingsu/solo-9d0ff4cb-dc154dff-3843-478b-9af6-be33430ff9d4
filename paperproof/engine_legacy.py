"""【改造前参考实现 / 基准对照】包装方向标翻折引擎（物化层栈版本）。

本文件逐行保留重构前 ``paperproof.engine`` 的算法：每个板格的栈都是真实
``List[Layer]``，每次折前 ``copy.deepcopy`` 整块板做快照，折叠时把静止侧
每层 ``clone``、把被翻侧整栈 ``reversed`` 后逐层 ``clone`` + 翻面 + 反射。

唯一与旧产品代码的差异：

* ``MAX_GRID`` 放宽到 64，使基准脚本能用同一批 64×64 纸样做改造前后对比
  （尺寸上限是产品约束，与折叠算法的工作量无关）；
* 增加 ``session.work`` 工作量计数器（仅基准脚本读取，不影响任何行为）。

新的惰性栈实现见 :mod:`paperproof.engine`；两者在同一折法序列上的逐层
状态必须完全一致（见 tests/test_lazy_engine.py 的差分测试）。

坐标约定
========

* 原纸是 ``rows`` 行 × ``cols`` 列的方格。原始纸面坐标（材料坐标 ``P``）：
  - 列号 ``c`` 向右增大（原纸正面看，原纸右边方向 = +x）；
  - 行号 ``r`` 向下增大（即朝原纸下边；原纸上边是 ``r=0`` 一侧）。
  - 箭头方向用符号向量 ``(dx, dy)`` 表示，例如 ``(0,-1)`` 指向原纸上边。
  - 印记永久保存在 ``(c, r, face)`` 上，``face`` 为 ``'F'``（正面，初始朝上）
    或 ``'B'``（反面）。方向始终以原纸材料坐标 ``P`` 记录，因此随纸翻转。

* 当前叠放视图使用板坐标 ``B``：屏幕向右为 +x、向下为 +y；``board[y][x]``
  是该格位置上的层栈，栈按**自底向上**排列，``stack[-1]`` 是最上层、
  即当前唯一露在外面、可以盖印的面。

* 每一层（一张原始格的一个物理小面在当前叠放中的状态）记录：
  - ``oc / orow``：原始格身份；
  - ``face``：当前朝上（朝向观看者）的是哪一个物理面；
  - ``mx / my``：材料向量 ``P`` 到板向量 ``B`` 的线性符号映射
    ``B = (mx*Px, my*Py)``。所有折法都是沿横/竖格缝的 180° 翻面，
    所以映射始终是轴对齐的符号变换，不会出现 90° 旋转。

一次横折（缝在板坐标 ``y=k``，即第 ``k-1`` 行与第 ``k`` 行之间）：

* 被选一侧的每个旧行 ``y`` 反射到 ``y' = 2k - 1 - y``（格索引公式）；
* 反射的线性部分是 ``(bx, by) -> (bx, -by)``，故被翻层 ``my`` 取反；
* 180° 翻面使朝上的物理面 ``F <-> B``；
* 被翻侧的层栈整体倒序（``reversed``），再放到另一侧同位置栈的**上方**。

竖折完全对称：反射 ``x' = 2k - 1 - x``，``mx`` 取反。

折后新板是并集外包矩形并平移到非负索引，因此板始终是完整矩形，
尺寸沿折轴变为 ``max(k, H-k)``（横折）或 ``max(k, W-k)``（竖折），
严格小于折前尺寸。任意不等宽/不等高折法都会正确产生搭接与外伸。

展开视图（只读核对）
--------------------

* 正面视图：原纸上边朝上，屏幕向量就是 ``P`` 向量 ``(dx, dy)``。
* 反面视图：同样让原纸上边朝上；从背面看时原纸左右互换，
  所以屏幕向量为 ``(-dx, dy)``。
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

# 参考实现：为与新引擎跑同一批 64×64 纸样，把上限同步放宽（算法本身不变）。
MAX_GRID = 64

# 八个方向的符号向量（板坐标 / 材料坐标共用同一套符号约定）
DIRECTIONS: Dict[str, Tuple[int, int]] = {
    "up": (0, -1),
    "up-right": (1, -1),
    "right": (1, 0),
    "down-right": (1, 1),
    "down": (0, 1),
    "down-left": (-1, 1),
    "left": (-1, 0),
    "up-left": (-1, -1),
}

DIR_LABELS = {
    "up": "上",
    "up-right": "右上",
    "right": "右",
    "down-right": "右下",
    "down": "下",
    "down-left": "左下",
    "left": "左",
    "up-left": "左上",
}


class PaperError(ValueError):
    """所有可向用户展示的操作错误。"""


@dataclass
class Layer:
    """一个原始方格当前在叠放中的状态（同一格在任一时刻只在一个板格中）。"""

    oc: int          # 原始列 c
    orow: int        # 原始行 r
    face: str = "F"  # 当前朝上的物理面：'F' 正面 / 'B' 反面
    mx: int = 1      # 材料 x -> 板 x 的符号
    my: int = 1      # 材料 y -> 板 y 的符号

    def clone(self) -> "Layer":
        return Layer(self.oc, self.orow, self.face, self.mx, self.my)

    def material_to_board(self, dx: int, dy: int) -> Tuple[int, int]:
        return self.mx * dx, self.my * dy

    def board_to_material(self, bx: int, by: int) -> Tuple[int, int]:
        # 符号矩阵的逆就是它自己
        return self.mx * bx, self.my * by


@dataclass
class Mark:
    id: int
    dx: int  # 箭头在原纸材料坐标 P 下的方向分量
    dy: int


@dataclass
class FoldRecord:
    seq: int
    axis: str          # 'h' 横缝 / 'v' 竖缝
    k: int             # 缝的位置：横缝在第 k-1 与 k 行之间
    side: str          # h: 'top'|'bottom'；v: 'left'|'right'
    from_w: int
    from_h: int
    to_w: int
    to_h: int
    label: str
    snapshot: List[List[List[Layer]]] = field(repr=False, default_factory=list)


def _validate_size(rows: int, cols: int) -> Tuple[int, int]:
    if not isinstance(rows, int) or not isinstance(cols, int):
        raise PaperError("行数、列数必须是整数")
    if not (1 <= rows <= MAX_GRID and 1 <= cols <= MAX_GRID):
        raise PaperError(f"纸格尺寸必须在 1～{MAX_GRID} 之间（收到 {rows}×{cols}）")
    return rows, cols


def seam_label(axis: str, k: int, h: int, w: int, side: str) -> str:
    if axis == "h":
        moving = k if side == "top" else h - k
        if side == "top":
            return f"横缝第 {k} 道（第 {k} 行与第 {k+1} 行之间）：上侧 {k} 行向下翻面叠放"
        return f"横缝第 {k} 道（第 {k} 行与第 {k+1} 行之间）：下侧 {h-k} 行向上翻面叠放"
    moving = k if side == "left" else w - k
    if side == "left":
        return f"竖缝第 {k} 道（第 {k} 列与第 {k+1} 列之间）：左侧 {k} 列向右翻面叠放"
    return f"竖缝第 {k} 道（第 {k} 列与第 {k+1} 列之间）：右侧 {w-k} 列向左翻面叠放"


class PaperSession:
    """一次打样会话：纸张、当前叠放板、永久印记、逐道折历史。"""

    def __init__(self, rows: int = 4, cols: int = 4):
        self.rows, self.cols = _validate_size(rows, cols)
        self.marks: Dict[Tuple[int, int, str], List[Mark]] = {}
        self.history: List[FoldRecord] = []
        self.mark_seq = 0
        self.fold_seq = 0
        # 基准工作量计数（改造前物化路径）：
        # layer_clones   —— 折叠中显式 clone 的 Layer 数（静止侧 + 被翻侧每层）
        # layer_flips    —— 其中被反射/翻面的移动层数量
        # snapshot_layers—— 折前 deepcopy 快照复制的 Layer 数（恒为 rows*cols）
        # board_cells    —— 折叠处理过的当前板格数
        self.work: Dict[str, int] = {
            "layer_clones": 0,
            "layer_flips": 0,
            "snapshot_layers": 0,
            "board_cells": 0,
        }
        self._init_board()

    def _init_board(self) -> None:
        # board[y][x]：自底向上的 Layer 列表；初始每格只有一个正面朝上的原始层
        self.board: List[List[List[Layer]]] = [
            [[Layer(oc=c, orow=r)] for c in range(self.cols)]
            for r in range(self.rows)
        ]

    # ------------------------------------------------------------------ folds
    def fold(self, axis: str, k: int, side: str) -> FoldRecord:
        w = len(self.board[0])
        h = len(self.board)
        if axis not in ("h", "v"):
            raise PaperError("折缝方向只能是 'h'（横）或 'v'（竖）")
        if axis == "h":
            if not isinstance(k, int) or not (1 <= k <= h - 1):
                raise PaperError(f"横缝位置 k 必须在 1～{h-1} 之间（当前板为 {w}×{h}）")
            if side not in ("top", "bottom"):
                raise PaperError("横折只能选择 'top'（上侧）或 'bottom'（下侧）")
        else:
            if not isinstance(k, int) or not (1 <= k <= w - 1):
                raise PaperError(f"竖缝位置 k 必须在 1～{w-1} 之间（当前板为 {w}×{h}）")
            if side not in ("left", "right"):
                raise PaperError("竖折只能选择 'left'（左侧）或 'right'（右侧）")

        snapshot = copy.deepcopy(self.board)
        self.work["snapshot_layers"] += self.rows * self.cols

        if axis == "h":
            new_board = self._fold_horizontal(k, side, w, h)
            new_w, new_h = w, len(new_board)
        else:
            new_board = self._fold_vertical(k, side, w, h)
            new_w, new_h = len(new_board[0]), h

        self.fold_seq += 1
        record = FoldRecord(
            seq=self.fold_seq,
            axis=axis,
            k=k,
            side=side,
            from_w=w,
            from_h=h,
            to_w=new_w,
            to_h=new_h,
            label=seam_label(axis, k, h, w, side),
            snapshot=snapshot,
        )
        self.history.append(record)
        self.board = new_board
        return record

    def _fold_horizontal(self, k: int, side: str, w: int, h: int):
        # 每个旧行落到的原始板坐标（平移前）
        raw_y: List[int] = []
        moving_rows: List[bool] = []
        for y in range(h):
            moving = (side == "top" and y < k) or (side == "bottom" and y >= k)
            moving_rows.append(moving)
            raw_y.append((2 * k - 1 - y) if moving else y)
        min_y = min(raw_y)
        max_y = max(raw_y)
        new_h = max_y - min_y + 1
        new_board: List[List[List[Layer]]] = [
            [[] for _ in range(w)] for _ in range(new_h)
        ]

        # 先放静止侧（保持原栈顺序与层状态）
        for y in range(h):
            if moving_rows[y]:
                continue
            ty = raw_y[y] - min_y
            for x in range(w):
                self.work["board_cells"] += 1
                stack = self.board[y][x]
                self.work["layer_clones"] += len(stack)
                new_board[ty][x] = [layer.clone() for layer in stack]

        # 再把被翻侧的每个栈倒序、翻面、反射后叠到目标栈上方
        for y in range(h):
            if not moving_rows[y]:
                continue
            ty = raw_y[y] - min_y
            for x in range(w):
                self.work["board_cells"] += 1
                packet: List[Layer] = []
                for layer in reversed(self.board[y][x]):
                    flipped = layer.clone()
                    self.work["layer_clones"] += 1
                    self.work["layer_flips"] += 1
                    flipped.my = -flipped.my          # 横向反射线性部分
                    flipped.face = "B" if flipped.face == "F" else "F"
                    packet.append(flipped)            # reversed 后自底向上
                new_board[ty][x].extend(packet)
        return new_board

    def _fold_vertical(self, k: int, side: str, w: int, h: int):
        raw_x: List[int] = []
        moving_cols: List[bool] = []
        for x in range(w):
            moving = (side == "left" and x < k) or (side == "right" and x >= k)
            moving_cols.append(moving)
            raw_x.append((2 * k - 1 - x) if moving else x)
        min_x = min(raw_x)
        max_x = max(raw_x)
        new_w = max_x - min_x + 1
        new_board: List[List[List[Layer]]] = [
            [[] for _ in range(new_w)] for _ in range(h)
        ]

        for x in range(w):
            if moving_cols[x]:
                continue
            tx = raw_x[x] - min_x
            for y in range(h):
                self.work["board_cells"] += 1
                stack = self.board[y][x]
                self.work["layer_clones"] += len(stack)
                new_board[y][tx] = [layer.clone() for layer in stack]

        for x in range(w):
            if not moving_cols[x]:
                continue
            tx = raw_x[x] - min_x
            for y in range(h):
                self.work["board_cells"] += 1
                packet: List[Layer] = []
                for layer in reversed(self.board[y][x]):
                    flipped = layer.clone()
                    self.work["layer_clones"] += 1
                    self.work["layer_flips"] += 1
                    flipped.mx = -flipped.mx          # 竖向反射线性部分
                    flipped.face = "B" if flipped.face == "F" else "F"
                    packet.append(flipped)
                new_board[y][tx].extend(packet)
        return new_board

    def undo(self, steps: int = 1) -> int:
        """逐道退折；返回实际退回的道数。印记不受影响，始终留在原纸面。"""
        if not isinstance(steps, int) or steps < 1:
            raise PaperError("退折步数必须是正整数")
        done = 0
        while self.history and done < steps:
            record = self.history.pop()
            self.board = record.snapshot
            self.fold_seq = record.seq - 1
            done += 1
        return done

    def undo_all(self) -> int:
        if not self.history:
            return 0
        return self.undo(len(self.history))

    # ------------------------------------------------------------------ stamps
    def stamp(self, x: int, y: int, dx: int, dy: int) -> Dict:
        w = len(self.board[0])
        h = len(self.board)
        if not (0 <= x < w and 0 <= y < h):
            raise PaperError(f"盖印格超出当前叠放板范围（板为 {w}×{h}，收到 ({x},{y})）")
        if not (isinstance(dx, int) and isinstance(dy, int)):
            raise PaperError("箭头方向分量必须是整数")
        if dx == 0 and dy == 0:
            raise PaperError("箭头方向不能为零向量")
        if abs(dx) > 1 or abs(dy) > 1:
            raise PaperError("只支持八方向符号向量（分量为 -1/0/1）")

        stack = self.board[y][x]
        if not stack:
            raise PaperError("该格没有纸层，无法盖印")
        top = stack[-1]  # 只印最上层朝上的一面

        # 把板坐标方向反变换回原纸材料坐标方向
        mdx, mdy = top.board_to_material(dx, dy)
        self.mark_seq += 1
        mark = Mark(id=self.mark_seq, dx=mdx, dy=mdy)
        key = (top.oc, top.orow, top.face)
        self.marks.setdefault(key, []).append(mark)
        return {
            "mark_id": mark.id,
            "board_cell": {"x": x, "y": y},
            "board_dir": [dx, dy],
            "paper_cell": {"c": top.oc, "r": top.orow},
            "face": top.face,
            "material_dir": [mdx, mdy],
            "depth": len(stack),
        }

    def clear_marks(self) -> int:
        n = self.mark_count()
        self.marks.clear()
        return n

    def mark_count(self) -> int:
        return sum(len(v) for v in self.marks.values())

    # ------------------------------------------------------------- rendering
    def _arrow_payload(self, marks: List[Mark], layer: Layer) -> List[Dict]:
        out = []
        for m in marks:
            bx, by = layer.material_to_board(m.dx, m.dy)
            out.append({"id": m.id, "dir": [bx, by], "paper_dir": [m.dx, m.dy]})
        return out

    def payload(self) -> Dict:
        w = len(self.board[0])
        h = len(self.board)
        cells: List[Dict] = []
        for y in range(h):
            for x in range(w):
                stack = self.board[y][x]
                top = stack[-1]
                arrows = self._arrow_payload(
                    self.marks.get((top.oc, top.orow, top.face), []), top
                )
                cells.append(
                    {
                        "x": x,
                        "y": y,
                        "depth": len(stack),
                        "top": {
                            "c": top.oc,
                            "r": top.orow,
                            "face": top.face,
                            "mx": top.mx,
                            "my": top.my,
                        },
                        "arrows": arrows,
                    }
                )

        front_cells: List[Dict] = []
        back_cells: List[Dict] = []
        for r in range(self.rows):
            for c in range(self.cols):
                f_marks = self.marks.get((c, r, "F"), [])
                b_marks = self.marks.get((c, r, "B"), [])
                front_cells.append(
                    {
                        "c": c,
                        "r": r,
                        "arrows": [
                            {"id": m.id, "dir": [m.dx, m.dy]} for m in f_marks
                        ],
                    }
                )
                # 反面归正视图：原纸上边仍朝上，左右镜像
                back_cells.append(
                    {
                        "c": c,
                        "r": r,
                        "arrows": [
                            {"id": m.id, "dir": [-m.dx, m.dy]} for m in b_marks
                        ],
                    }
                )

        return {
            "rows": self.rows,
            "cols": self.cols,
            "board": {"w": w, "h": h, "cells": cells},
            "unfolded": {
                "front": {"rows": self.rows, "cols": self.cols, "cells": front_cells},
                "back": {"rows": self.rows, "cols": self.cols, "cells": back_cells},
            },
            "history": [
                {
                    "seq": rec.seq,
                    "axis": rec.axis,
                    "k": rec.k,
                    "side": rec.side,
                    "from": [rec.from_w, rec.from_h],
                    "to": [rec.to_w, rec.to_h],
                    "label": rec.label,
                }
                for rec in self.history
            ],
            "can_undo": bool(self.history),
            "fold_count": len(self.history),
            "mark_count": self.mark_count(),
        }

    # ------------------------------------------------------------- invariants
    def layer_identity_multiset(self) -> List[Tuple[int, int, str]]:
        """返回当前板上全部层的 (原始列, 原始行, 当前朝上的面) 列表。"""
        ids: List[Tuple[int, int, str]] = []
        for row in self.board:
            for stack in row:
                for layer in stack:
                    ids.append((layer.oc, layer.orow, layer.face))
        return ids

    def assert_invariants(self) -> None:
        """自检：层总数不变、每个原始格恰好出现一次、栈非空。"""
        total = 0
        origins: List[Tuple[int, int]] = []
        for y, row in enumerate(self.board):
            for x, stack in enumerate(row):
                assert stack, f"板格 ({x},{y}) 栈为空"
                total += len(stack)
                for layer in stack:
                    origins.append((layer.oc, layer.orow))
                    assert layer.mx in (1, -1) and layer.my in (1, -1)
                    assert layer.face in ("F", "B")
        assert total == self.rows * self.cols, (total, self.rows * self.cols)
        assert sorted(origins) == sorted(
            [(c, r) for r in range(self.rows) for c in range(self.cols)]
        )
