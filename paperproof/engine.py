"""包装方向标翻折/盖印核心模型（纯标准库，不依赖 Flask）——惰性层栈版。

坐标约定
========

* 原纸是 ``rows`` 行 × ``cols`` 列的方格。原始纸面坐标（材料坐标 ``P``）：
  - 列号 ``c`` 向右增大（原纸正面看，原纸右边方向 = +x）；
  - 行号 ``r`` 向下增大（即朝原纸下边；原纸上边是 ``r=0`` 一侧）。
  - 箭头方向用符号向量 ``(dx, dy)`` 表示，例如 ``(0,-1)`` 指向原纸上边。
  - 印记永久保存在 ``(c, r, face)`` 上，``face`` 为 ``'F'``（正面，初始朝上）
    或 ``'B'``（反面）。方向始终以原纸材料坐标 ``P`` 记录，因此随纸翻转。

* 当前叠放视图使用板坐标 ``B``：屏幕向右为 +x、向下为 +y；``board[y][x]``
  是该格位置上的**惰性层栈**（:class:`Stack`），栈按**自底向上**排列，
  ``stack.top()`` / ``stack[-1]`` 是最上层、即当前唯一露在外面、可以盖印的面。

* 每一层（一张原始格的一个物理小面在当前叠放中的状态）记录：
  ``oc / orow`` 原始格身份、``face`` 当前朝上的物理面、``mx / my`` 材料向量
  ``P`` 到板向量 ``B`` 的轴对齐符号映射 ``B = (mx*Px, my*Py)``。

惰性层栈（本次改造的核心）
--------------------------

旧实现把每个板格的栈物化成真实 ``List[Layer]``：每折一道，就要 deepcopy
整块板，并把**所有**栈里的每一层 clone / 倒序 / 翻面 / 反射——即使纸包已经
只剩几格、每格厚达上千层，下一道折仍要复制全部 ``rows*cols`` 个层对象。

新实现中 :class:`Stack` 是一棵不可变的「栈表达式」DAG，折一道只在**板格
粒度**上构造少量节点，完全不遍历、不复制任何厚栈里的层：

* :class:`LeafStack`：初始单个原始层（每个原纸格一个，全会话共享身份）；
* :class:`ConcatStack`：两段栈首尾相接（静止侧栈在下，被翻纸包在上）；
* :class:`FlipStack`：表示源栈整体**倒序**，且每层施加一次折轴反射
  （横折 ``my`` 取反 + ``F<->B``；竖折 ``mx`` 取反 + ``F<->B``）。

于是：

* ``len(stack)`` / ``stack.depth`` 是构造时就知道的 O(1) 元数据；
* ``stack.top()``、``stack.bottom()``、``stack[i]``（按自底向上层号取一层）
  只沿表达式的一条脊下降并求值途经的折变换，代价是 ``O(折痕链长)`` 而与
  栈厚无关，**绝不会先展开整栈**；
* 只有显式调用 ``stack.iter_layers()`` / :meth:`PaperSession.enumerate_stack`
  时，才自底向上逐层求值出每层的原纸格、朝面与方向映射（需要核对时才付
  这个 O(层数) 的代价）。

栈节点不可变，所以折前快照只需浅拷贝板网格（一行引用），旧板与新板安全
共享栈节点；逐道退折、历史跳退、退到中途换折法都能精确恢复每层状态。

一次横折（缝在板坐标 ``y=k``，即第 ``k-1`` 行与第 ``k`` 行之间）：

* 被选一侧的每个旧行 ``y`` 反射到 ``y' = 2k - 1 - y``（格索引公式）；
* 反射的线性部分是 ``(bx, by) -> (bx, -by)``，故被翻层 ``my`` 取反；
* 180° 翻面使朝上的物理面 ``F <-> B``；
* 被翻侧的层栈用 :class:`FlipStack` 表示倒序+翻面+反射，再以
  :class:`ConcatStack` 叠到另一侧同位置栈的**上方**。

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

from dataclasses import dataclass, field
from typing import Dict, Iterator, List, Optional, Tuple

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
    """一个原始方格当前在叠放中的状态（同一格在任一时刻只在一个板格中）。

    惰性栈在求值时才构造本对象；折路径本身不构造/复制 Layer。
    约定 Layer 为只读值对象：变换总是生成新的 Layer，不就地修改。
    """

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


def apply_fold_transform(layer: Layer, axis: str) -> Layer:
    """对一层施加一次 180° 折翻面的状态变换（返回新 Layer）。

    axis='h' 横折：板 y 反射 => my 取反，正反面互换；
    axis='v' 竖折：板 x 反射 => mx 取反，正反面互换。
    """
    face = "B" if layer.face == "F" else "F"
    if axis == "h":
        return Layer(layer.oc, layer.orow, face, layer.mx, -layer.my)
    if axis == "v":
        return Layer(layer.oc, layer.orow, face, -layer.mx, layer.my)
    raise PaperError(f"折轴只能是 'h' 或 'v'，收到 {axis!r}")


# ---------------------------------------------------------------------------
# 惰性层栈表达式
# ---------------------------------------------------------------------------
def _compose_leaf(layer: Layer, parity_h: int, parity_v: int) -> Layer:
    """把一条表达式脊上累计的横/竖折变换一次合成到叶子层上。

    每种折变换都是对 ``(face, mx, my)`` 的对合：横折翻 face + 取反 my，
    竖折翻 face + 取反 mx；两类变换作用在互不相交的字段（face 的翻转
    按奇偶相加），故与经过顺序无关，可用 ``(横折次数奇偶, 竖折次数奇偶)``
    汇总，最后只构造一个 Layer。
    """
    face = layer.face
    if (parity_h + parity_v) & 1:
        face = "B" if face == "F" else "F"
    return Layer(
        layer.oc,
        layer.orow,
        face,
        -layer.mx if parity_v & 1 else layer.mx,
        -layer.my if parity_h & 1 else layer.my,
    )


def _resolve_index(root: "Stack", index: int) -> Layer:
    """按自底向上层号沿表达式脊定位一个叶子并求值出该层（只构造一个 Layer）。

    经过 Flip 节点时把输出层号反射回源栈层号并累加折轴奇偶；
    经过 Concat 节点时按各段深度选段。全程不遍历、不复制整栈。
    """
    node: "Stack" = root
    parity_h = 0
    parity_v = 0
    while True:
        if isinstance(node, LeafStack):
            return _compose_leaf(node.layer, parity_h, parity_v)
        if isinstance(node, ConcatStack):
            if index < node.a.depth:
                node = node.a
            else:
                index -= node.a.depth
                node = node.b
            continue
        if isinstance(node, FlipStack):
            index = node.depth - 1 - index  # 倒序映射回源栈
            if node.axis == "h":
                parity_h += 1
            else:
                parity_v += 1
            node = node.source
            continue
        raise PaperError(f"未知栈表达式节点：{type(node).__name__}")


def _walk_layers(node: "Stack", reverse: bool, parity_h: int, parity_v: int) -> Iterator[Layer]:
    """按给定方向递归遍历表达式树，自底向上（或自顶向下）产出求值后的层。

    ``reverse=True`` 表示按该节点栈的**自顶向下**顺序产出。穿过 Flip 时
    顺序反转（源要以相反方向遍历）并把本轴折变换计入奇偶；Concat 按
    方向交换两段顺序。每个叶子最终只构造一个 Layer。
    """
    if isinstance(node, LeafStack):
        yield _compose_leaf(node.layer, parity_h, parity_v)
        return
    if isinstance(node, ConcatStack):
        if not reverse:
            yield from _walk_layers(node.a, False, parity_h, parity_v)
            yield from _walk_layers(node.b, False, parity_h, parity_v)
        else:
            yield from _walk_layers(node.b, True, parity_h, parity_v)
            yield from _walk_layers(node.a, True, parity_h, parity_v)
        return
    if isinstance(node, FlipStack):
        if node.axis == "h":
            parity_h += 1
        else:
            parity_v += 1
        yield from _walk_layers(node.source, not reverse, parity_h, parity_v)
        return
    raise PaperError(f"未知栈表达式节点：{type(node).__name__}")


class Stack:
    """不可变层栈：自底向上的 :class:`Layer` 序列的惰性描述。

    子类用表达式节点表示栈；``depth`` 始终已知（O(1)）。单层出取走
    :meth:`layer_at` / :meth:`top` / :meth:`bottom`，只沿表达式脊下降；
    全量枚举走 :meth:`iter_layers`（一次树遍历，O(节点数+层数)）。
    """

    __slots__ = ("depth",)

    depth: int

    def top(self) -> Layer:
        """最上层（栈顶）当前状态；不展开整栈。"""
        return self.layer_at(self.depth - 1)

    def bottom(self) -> Layer:
        """最底层（栈底）当前状态；不展开整栈。"""
        return self.layer_at(0)

    def layer_at(self, index: int) -> Layer:
        """按**自底向上**层号取一层（支持负索引）；不先展开整栈。"""
        if isinstance(index, bool):
            index = int(index)
        if not isinstance(index, int):
            raise TypeError("层号必须是整数")
        if index < 0:
            index += self.depth
        if not 0 <= index < self.depth:
            raise IndexError(f"层号 {index} 超出栈深度 {self.depth}")
        return _resolve_index(self, index)

    def iter_layers(self) -> Iterator[Layer]:
        """自底向上逐层求值枚举（显式核对时才调用；O(表达式节点+栈厚)）。"""
        yield from _walk_layers(self, False, 0, 0)

    def __len__(self) -> int:
        return self.depth

    def __getitem__(self, key):
        if isinstance(key, slice):
            indices = range(*key.indices(self.depth))
            return [self.layer_at(i) for i in indices]
        return self.layer_at(key)

    def __iter__(self) -> Iterator[Layer]:
        return self.iter_layers()

    def __repr__(self) -> str:
        return f"{type(self).__name__}(depth={self.depth})"


class LeafStack(Stack):
    """单个原始层（初始纸每格一个）。"""

    __slots__ = ("layer",)

    def __init__(self, layer: Layer):
        self.layer = layer
        self.depth = 1


class ConcatStack(Stack):
    """两段栈首尾相接：自底向上先 ``a`` 后 ``b``（折叠时静止段在下、翻包在上）。"""

    __slots__ = ("a", "b")

    def __init__(self, a: Stack, b: Stack):
        self.a = a
        self.b = b
        self.depth = a.depth + b.depth


class FlipStack(Stack):
    """一次折叠作用在整栈上的惰性结果。

    输出序列（自底向上）= 源栈序列倒序，且每一层施加 ``axis`` 折变换
    （反射符号取反 + 正反面翻转）。构造时不遍历源栈。
    """

    __slots__ = ("source", "axis")

    def __init__(self, source: Stack, axis: str):
        if axis not in ("h", "v"):
            raise PaperError(f"折轴只能是 'h' 或 'v'，收到 {axis!r}")
        self.source = source
        self.axis = axis
        self.depth = source.depth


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
    # 折前板网格的浅拷贝（行列表）；其中 Stack 节点不可变、与旧板共享。
    snapshot: List[List[Stack]] = field(repr=False, default_factory=list)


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
    """一次打样会话：纸张、当前叠放板（惰性层栈）、永久印记、逐道折历史。"""

    def __init__(self, rows: int = 4, cols: int = 4):
        self.rows, self.cols = _validate_size(rows, cols)
        self.marks: Dict[Tuple[int, int, str], List[Mark]] = {}
        self.history: List[FoldRecord] = []
        self.mark_seq = 0
        self.fold_seq = 0
        self._init_board()

    def _init_board(self) -> None:
        # board[y][x]：自底向上的惰性栈；初始每格只有一个正面朝上的原始层
        self.board: List[List[Stack]] = [
            [LeafStack(Layer(oc=c, orow=r)) for c in range(self.cols)]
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

        # 快照只浅拷贝板网格：Stack 节点不可变，折路径不就地修改任何栈。
        snapshot = [row[:] for row in self.board]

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

    def _fold_horizontal(self, k: int, side: str, w: int, h: int) -> List[List[Stack]]:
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
        new_board: List[List[Optional[Stack]]] = [
            [None for _ in range(w)] for _ in range(new_h)
        ]

        # 静止侧：栈节点原样共享（顺序与层状态都不变）
        for y in range(h):
            if moving_rows[y]:
                continue
            ty = raw_y[y] - min_y
            for x in range(w):
                new_board[ty][x] = self.board[y][x]

        # 被翻侧：构造惰性 Flip（倒序+翻面+反射），叠到目标栈上方
        for y in range(h):
            if not moving_rows[y]:
                continue
            ty = raw_y[y] - min_y
            for x in range(w):
                packet = FlipStack(self.board[y][x], "h")
                base = new_board[ty][x]
                new_board[ty][x] = packet if base is None else ConcatStack(base, packet)

        return self._require_filled(new_board, new_h, w)

    def _fold_vertical(self, k: int, side: str, w: int, h: int) -> List[List[Stack]]:
        raw_x: List[int] = []
        moving_cols: List[bool] = []
        for x in range(w):
            moving = (side == "left" and x < k) or (side == "right" and x >= k)
            moving_cols.append(moving)
            raw_x.append((2 * k - 1 - x) if moving else x)
        min_x = min(raw_x)
        max_x = max(raw_x)
        new_w = max_x - min_x + 1
        new_board: List[List[Optional[Stack]]] = [
            [None for _ in range(new_w)] for _ in range(h)
        ]

        for x in range(w):
            if moving_cols[x]:
                continue
            tx = raw_x[x] - min_x
            for y in range(h):
                new_board[y][tx] = self.board[y][x]

        for x in range(w):
            if not moving_cols[x]:
                continue
            tx = raw_x[x] - min_x
            for y in range(h):
                packet = FlipStack(self.board[y][x], "v")
                base = new_board[y][tx]
                new_board[y][tx] = packet if base is None else ConcatStack(base, packet)

        return self._require_filled(new_board, h, new_w)

    @staticmethod
    def _require_filled(
        board: List[List[Optional[Stack]]], h: int, w: int
    ) -> List[List[Stack]]:
        # 反射并集必为连续矩形；这里只做防御性核对。
        for y in range(h):
            for x in range(w):
                if board[y][x] is None:
                    raise PaperError(f"折叠后板格 ({x},{y}) 没有任何纸层，几何映射异常")
        return board  # type: ignore[return-value]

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
        if stack.depth <= 0:
            raise PaperError("该格没有纸层，无法盖印")
        top = stack.top()  # 只印最上层朝上的一面；O(折痕链)，不展开整栈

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
            "depth": stack.depth,
        }

    def clear_marks(self) -> int:
        n = self.mark_count()
        self.marks.clear()
        return n

    def mark_count(self) -> int:
        return sum(len(v) for v in self.marks.values())

    # ------------------------------------------------- layer enumeration (lazy)
    def iter_cell_layers(self, x: int, y: int) -> Iterator[Layer]:
        """自底向上枚举指定板格栈中每一层的原纸格 / 朝面 / 方向映射。

        这是「需要时才展开整栈」的显式入口：返回生成器，逐层求值
        （``Layer.oc/orow/face/mx/my``），不在折叠/取顶路径上调用。
        """
        w = len(self.board[0])
        h = len(self.board)
        if not (0 <= x < w and 0 <= y < h):
            raise PaperError(f"层枚举格超出当前叠放板范围（板为 {w}×{h}，收到 ({x},{y})）")
        yield from self.board[y][x].iter_layers()

    def enumerate_stack(self, x: int, y: int) -> List[Layer]:
        """:meth:`iter_cell_layers` 的物化列表形式（自底向上）。"""
        return list(self.iter_cell_layers(x, y))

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
                top = stack.top()
                arrows = self._arrow_payload(
                    self.marks.get((top.oc, top.orow, top.face), []), top
                )
                cells.append(
                    {
                        "x": x,
                        "y": y,
                        "depth": stack.depth,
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
    def check_board(self) -> None:
        """随折轻量结构校验（O(当前板格数)）。

        只核对板为完整矩形、每格栈非空且 ``depth`` 为正、所有栈深度之和
        等于原纸格数。**不遍历、不复制任何厚栈的层**，供 HTTP 折叠路径
        每次折后调用；逐层恒等核对见 :meth:`assert_invariants`。
        """
        w = len(self.board[0])
        h = len(self.board)
        total = 0
        for y, row in enumerate(self.board):
            if len(row) != w:
                raise PaperError(f"叠放板第 {y} 行不是完整矩形（期望 {w} 格）")
            for x, stack in enumerate(row):
                if not isinstance(stack, Stack) or stack.depth <= 0:
                    raise PaperError(f"板格 ({x},{y}) 栈为空或结构非法")
                total += stack.depth
        if total != self.rows * self.cols:
            raise PaperError(
                f"叠放层总数 {total} 与原纸格数 {self.rows * self.cols} 不符"
            )

    def layer_identity_multiset(self) -> List[Tuple[int, int, str]]:
        """返回当前板上全部层的 (原始列, 原始行, 当前朝上的面) 列表（自底向上枚举）。"""
        ids: List[Tuple[int, int, str]] = []
        for row in self.board:
            for stack in row:
                for layer in stack.iter_layers():
                    ids.append((layer.oc, layer.orow, layer.face))
        return ids

    def assert_invariants(self) -> None:
        """完整自检（显式核对，会逐层枚举）：层总数不变、每个原始格恰好出现一次、
        栈非空、每层符号/面合法。"""
        total = 0
        origins: List[Tuple[int, int]] = []
        for y, row in enumerate(self.board):
            for x, stack in enumerate(row):
                assert isinstance(stack, Stack), f"板格 ({x},{y}) 不是惰性栈"
                assert stack.depth > 0, f"板格 ({x},{y}) 栈为空"
                total += stack.depth
                for layer in stack.iter_layers():
                    origins.append((layer.oc, layer.orow))
                    assert layer.mx in (1, -1) and layer.my in (1, -1)
                    assert layer.face in ("F", "B")
                    assert 0 <= layer.oc < self.cols and 0 <= layer.orow < self.rows
        assert total == self.rows * self.cols, (total, self.rows * self.cols)
        assert sorted(origins) == sorted(
            [(c, r) for r in range(self.rows) for c in range(self.cols)]
        )
