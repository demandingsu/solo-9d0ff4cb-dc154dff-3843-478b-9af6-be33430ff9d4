"""惰性层栈引擎的专项测试 + 与改造前物化栈实现的差分测试。

运行：
    PYTHONPATH=/workspace python3 -m unittest tests.test_lazy_engine -v
（纯标准库；差分对照用的 paperproof.engine_legacy 是改造前实现的参考副本。）
"""

import random
import unittest

from paperproof import engine as new_engine
from paperproof import engine_legacy as legacy_engine
from paperproof.engine import (
    ConcatStack,
    FlipStack,
    LeafStack,
    PaperError,
    PaperSession,
)


def stack_tuples(stack):
    """把任意一种栈（新惰性 Stack 或旧 list[Layer]）枚举成可比较元组。"""
    return [
        (layer.oc, layer.orow, layer.face, layer.mx, layer.my)
        for layer in stack
    ]


def board_signature(session):
    """整板逐层状态签名：每个板格的深度 + 自底向上全部层状态。"""
    sig = []
    for y, row in enumerate(session.board):
        for x, stack in enumerate(row):
            sig.append(((x, y), len(stack), stack_tuples(stack)))
    return sig


def marks_signature(session):
    return {
        key: [(m.dx, m.dy) for m in marks]
        for key, marks in sorted(session.marks.items())
    }


class TestLazyStackPrimitives(unittest.TestCase):
    def test_hand_case_2x2_horizontal(self):
        s = PaperSession(2, 2)
        s.fold("h", 1, "top")
        stack = s.board[0][0]
        self.assertIsInstance(stack, ConcatStack)
        # 协议兼容：len / 负索引 / 解包 / 迭代
        self.assertEqual(len(stack), 2)
        bottom, top = stack
        self.assertEqual((bottom.oc, bottom.orow, bottom.face, bottom.mx, bottom.my),
                         (0, 1, "F", 1, 1))
        self.assertEqual((top.oc, top.orow, top.face, top.mx, top.my),
                         (0, 0, "B", 1, -1))
        self.assertEqual(stack.top(), stack[-1])
        self.assertEqual(stack.bottom(), stack[0])
        # 显式枚举 API 与索引结果一致
        enum = s.enumerate_stack(0, 0)
        self.assertEqual(
            [(L.oc, L.orow, L.face, L.mx, L.my) for L in enum],
            [(0, 1, "F", 1, 1), (0, 0, "B", 1, -1)],
        )

    def test_index_by_layer_number_does_not_depend_on_depth(self):
        # 64×64 经等分减半折到 2×2：每格 1024 层
        s = PaperSession(64, 64)
        h = 64
        while h > 2:
            s.fold("h", h // 2, "top")
            h = len(s.board)
        w = 64
        while w > 2:
            s.fold("v", w // 2, "left")
            w = len(s.board[0])
        self.assertEqual((len(s.board), len(s.board[0])), (2, 2))
        stack = s.board[0][0]
        self.assertEqual(stack.depth, 1024)
        enumerated = stack_tuples(stack)
        self.assertEqual(len(enumerated), 1024)
        # 按层号取任意一层都与全枚举对应层一致，且只求值一条表达式脊
        for i in (0, 1, 511, 512, 1023, -1, -512):
            got = stack[i]
            self.assertEqual(
                (got.oc, got.orow, got.face, got.mx, got.my),
                enumerated[i],
                msg=f"layer_at({i}) mismatch",
            )
        s.assert_invariants()
        s.check_board()

    def test_fold_and_check_construct_zero_layers(self):
        """折叠与随折轻量校验不得构造/复制任何 Layer（只建栈表达式节点）。"""
        s = PaperSession(16, 16)
        # 先折到 2×2（每格 64 层），制造厚叠层
        h = 16
        while h > 2:
            s.fold("h", h // 2, "top")
            h = len(s.board)
        w = 16
        while w > 2:
            s.fold("v", w // 2, "left")
            w = len(s.board[0])
        self.assertEqual(s.board[0][0].depth, 64)

        orig_init = new_engine.Layer.__init__
        count = [0]

        def counted_init(self, *args, **kwargs):
            count[0] += 1
            return orig_init(self, *args, **kwargs)

        new_engine.Layer.__init__ = counted_init
        try:
            count[0] = 0
            rec = s.fold("h", 1, "top")  # 厚栈上再折一道（2×2 -> 2×1）
            self.assertEqual((rec.to_w, rec.to_h), (2, 1))
            self.assertEqual(count[0], 0, "折叠路径不得构造 Layer 对象")
            s.check_board()
            self.assertEqual(count[0], 0, "随折校验不得构造 Layer 对象")
            # 取栈顶/单层才允许求值出 Layer
            _ = s.board[0][0].top()
            self.assertGreater(count[0], 0)
        finally:
            new_engine.Layer.__init__ = orig_init

    def test_snapshot_is_shallow_grid_and_undo_restores(self):
        s = PaperSession(8, 8)
        before_cell = s.board[0][0]  # 折前的栈节点
        s.fold("h", 4, "top")
        rec = s.history[0]
        # 快照只浅拷贝板网格：行列表是新列表，但栈节点对象不可变、直接共享
        self.assertIsNot(rec.snapshot[0], s.board[0])
        self.assertIs(rec.snapshot[0][0], before_cell)
        self.assertEqual(s.undo(1), 1)
        self.assertEqual((len(s.board), len(s.board[0])), (8, 8))
        self.assertIs(s.board[0][0], before_cell)
        self.assertTrue(all(st.depth == 1 for row in s.board for st in row))
        s.assert_invariants()


class TestDifferentialVsLegacy(unittest.TestCase):
    """同一操作序列下，新惰性引擎与改造前物化引擎的逐层状态必须完全一致。"""

    def _drive(self, seeds, label):
        for trial, seed in enumerate(seeds):
            rng = random.Random(seed)
            rows = rng.randint(1, 12)
            cols = rng.randint(1, 12)
            new = PaperSession(rows, cols)
            old = legacy_engine.PaperSession(rows, cols)
            self.assertEqual(board_signature(new), board_signature(old),
                             msg=f"{label} seed={seed} initial")

            def choices(session):
                H, W = len(session.board), len(session.board[0])
                ch = []
                if H >= 2:
                    for k in range(1, H):
                        ch += [("h", k, "top"), ("h", k, "bottom")]
                if W >= 2:
                    for k in range(1, W):
                        ch += [("v", k, "left"), ("v", k, "right")]
                return ch

            for step in range(rng.randint(1, 16)):
                op = rng.random()
                if op < 0.62:
                    ch = choices(new)
                    if not ch:
                        break
                    axis, k, side = rng.choice(ch)
                    r1 = new.fold(axis, k, side)
                    r2 = old.fold(axis, k, side)
                    self.assertEqual((r1.seq, r1.to_w, r1.to_h),
                                     (r2.seq, r2.to_w, r2.to_h),
                                     msg=f"{label} seed={seed} fold {step}")
                elif op < 0.85 and new.history:
                    steps = rng.randint(1, len(new.history))
                    self.assertEqual(new.undo(steps), old.undo(steps))
                else:
                    x = rng.randrange(len(new.board[0]))
                    y = rng.randrange(len(new.board))
                    d = rng.choice([(0, -1), (1, 0), (0, 1), (-1, 0),
                                    (1, -1), (-1, 1), (1, 1), (-1, -1)])
                    i1 = new.stamp(x, y, *d)
                    i2 = old.stamp(x, y, *d)
                    self.assertEqual(
                        (i1["paper_cell"], i1["face"], i1["material_dir"], i1["depth"]),
                        (i2["paper_cell"], i2["face"], i2["material_dir"], i2["depth"]),
                        msg=f"{label} seed={seed} stamp {step}",
                    )
                self.assertEqual(board_signature(new), board_signature(old),
                                 msg=f"{label} seed={seed} step={step} state")
                self.assertEqual(marks_signature(new), marks_signature(old),
                                 msg=f"{label} seed={seed} step={step} marks")
                new.check_board()
                new.assert_invariants()
                old.assert_invariants()

            # 历史跳退到起点后全部恢复
            self.assertEqual(new.undo_all(), old.undo_all())
            self.assertEqual(board_signature(new), board_signature(old))
            self.assertEqual(marks_signature(new), marks_signature(old))
            for r in range(rows):
                for c in range(cols):
                    st = new.board[r][c]
                    self.assertEqual(st.depth, 1)
                    L = st.top()
                    self.assertEqual((L.oc, L.orow, L.face, L.mx, L.my),
                                     (c, r, "F", 1, 1))

    def test_random_sequences_small(self):
        self._drive(
            [20261203 + i for i in range(40)],
            "random-small",
        )

    def test_scripted_unequal_and_mid_refold(self):
        # 不等长折法搭接/外伸 + 退中途换折法：与旧实现逐格逐层对照
        new = PaperSession(4, 4)
        old = legacy_engine.PaperSession(4, 4)
        ops = [
            ("fold", "h", 3, "top"),
            ("fold", "v", 3, "left"),
            ("stamp", 0, 0, (0, -1)),
            ("undo", 1),
            ("fold", "v", 1, "right"),   # 退到横折后的 3×4 板，换一种竖折
            ("stamp", 2, 1, (1, 1)),
            ("undo", 2),                 # 历史跳退：一次退掉剩余两道
        ]
        for op in ops:
            kind = op[0]
            if kind == "fold":
                _, axis, k, side = op
                new.fold(axis, k, side)
                old.fold(axis, k, side)
            elif kind == "stamp":
                _, x, y, d = op
                new.stamp(x, y, *d)
                old.stamp(x, y, *d)
            else:
                new.undo(op[1])
                old.undo(op[1])
            self.assertEqual(board_signature(new), board_signature(old))
            self.assertEqual(marks_signature(new), marks_signature(old))
        self.assertEqual(new.history, [])
        self.assertEqual(board_signature(new), board_signature(old))

    def test_large_thick_undo_refold_matches_legacy(self):
        """64×64 等分折到 2×2（1024 层/格）→ 盖印 → 跳退若干道 → 换折法，
        新引擎每层状态必须与物化旧实现一致。"""
        for n in (16, 32, 64):
            new = PaperSession(n, n)
            old = legacy_engine.PaperSession(n, n)

            def halve(session):
                h = len(session.board)
                while h > 2:
                    session.fold("h", h // 2, "top")
                    h = len(session.board)
                w = len(session.board[0])
                while w > 2:
                    session.fold("v", w // 2, "left")
                    w = len(session.board[0])

            halve(new)
            halve(old)
            self.assertEqual(board_signature(new), board_signature(old),
                             msg=f"n={n} after halve")
            self.assertEqual(new.board[0][0].depth, n * n // 4)

            info_n = new.stamp(0, 0, 0, -1)
            info_o = old.stamp(0, 0, 0, -1)
            self.assertEqual(
                (info_n["paper_cell"], info_n["face"], info_n["material_dir"]),
                (info_o["paper_cell"], info_o["face"], info_o["material_dir"]),
            )
            self.assertEqual(marks_signature(new), marks_signature(old))

            # 跳退 3 道（回到竖折减半中途），再换一种折法
            self.assertEqual(new.undo(3), old.undo(3))
            self.assertEqual(board_signature(new), board_signature(old),
                             msg=f"n={n} after jump-back")
            H, W = len(new.board), len(new.board[0])
            if W >= 2:
                new.fold("v", 1, "right")
                old.fold("v", 1, "right")
            if H >= 2:
                new.fold("h", 1, "bottom")
                old.fold("h", 1, "bottom")
            self.assertEqual(board_signature(new), board_signature(old),
                             msg=f"n={n} after refold-different")
            new.assert_invariants()
            old.assert_invariants()

            # 全部跳退回平铺，印记仍在原纸面且两引擎一致
            new.undo_all()
            old.undo_all()
            self.assertEqual(board_signature(new), board_signature(old))
            self.assertEqual(marks_signature(new), marks_signature(old))
            self.assertEqual(new.mark_count(), 1)


class TestLargeGridTrialFlow(unittest.TestCase):
    def test_64x64_fold_stamp_undo_refold_cycle(self):
        s = PaperSession(64, 64)
        self.assertEqual((s.rows, s.cols, new_engine.MAX_GRID), (64, 64, 64))
        # 试折大纸：几道不等/等分折把板收小
        s.fold("h", 32, "top")   # 64×64 -> 64×32
        s.fold("v", 16, "left")  # -> 48? max(16,48)=48 列（不等分，产生外伸）
        s.check_board()
        s.assert_invariants()
        w, h = len(s.board[0]), len(s.board)
        self.assertLess(w * h, 64 * 64)
        # 盖印（只盖栈顶）
        info = s.stamp(0, 0, 1, 0)
        self.assertIn(info["face"], ("F", "B"))
        # 枚举核对：该格栈内每一层都能自底向上取出且身份覆盖
        layers = s.enumerate_stack(0, 0)
        self.assertEqual(len(layers), info["depth"])
        # 跳退一道再换折法
        s.undo(1)
        s.fold("h", 1, "bottom")
        s.check_board()
        s.assert_invariants()
        # 逐道退完，印记保留、纸面恢复
        s.undo_all()
        self.assertEqual((len(s.board), len(s.board[0])), (64, 64))
        self.assertEqual(s.mark_count(), 1)
        self.assertTrue(all(st.depth == 1 for row in s.board for st in row))
        p = s.payload()
        self.assertEqual(p["rows"], 64)
        self.assertEqual(p["cols"], 64)
        self.assertEqual(len(p["unfolded"]["front"]["cells"]), 4096)
        self.assertEqual(len(p["unfolded"]["back"]["cells"]), 4096)


if __name__ == "__main__":
    unittest.main(verbosity=2)
