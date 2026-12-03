"""翻折引擎的单元测试：手工推导的小例子 + 随机折法性质检查。

运行：
    PYTHONPATH=/workspace python3 -m unittest tests.test_engine -v
（在 /workspace 下；引擎本身只用标准库。）
"""

import random
import unittest

from paperproof.engine import PaperError, PaperSession
from paperproof.demo import execute as run_demo


class TestInitialState(unittest.TestCase):
    def test_default_and_bounds(self):
        s = PaperSession(4, 4)
        self.assertEqual((len(s.board), len(s.board[0])), (4, 4))
        self.assertEqual(s.mark_count(), 0)
        self.assertFalse(s.payload()["can_undo"])

    def test_size_limits(self):
        PaperSession(1, 1)
        PaperSession(16, 16)
        PaperSession(64, 64)  # 试印页上限已放宽到 64×64
        for bad in [(0, 4), (65, 4), (4, 0), (4, 65), ("4", 4)]:
            with self.assertRaises(PaperError):
                PaperSession(*bad)

    def test_invariants_initial(self):
        s = PaperSession(3, 5)
        s.assert_invariants()
        ids = s.layer_identity_multiset()
        self.assertEqual(len(ids), 15)
        self.assertEqual({(c, r) for c, r, _ in ids},
                         {(c, r) for r in range(3) for c in range(5)})
        self.assertTrue(all(face == "F" for _, _, face in ids))


class TestSingleHorizontalFold(unittest.TestCase):
    """2 行 × 2 列，横缝 k=1，上侧向下。

    手算：上格 r=0 反射到板行 y=1（平移后 y'=0），与原下格 r=1 合并；
    合并栈自底向上 = [原(r=1) 正面(+1,+1), 原(r=0) 反面(my=-1)]，
    最上层是原纸第 1 行（r=0）的反面。
    """

    def setUp(self):
        self.s = PaperSession(2, 2)
        self.rec = self.s.fold("h", 1, "top")

    def test_dimensions_and_depth(self):
        self.assertEqual((self.rec.to_w, self.rec.to_h), (2, 1))
        self.assertEqual((len(self.s.board), len(self.s.board[0])), (1, 2))
        self.assertEqual([len(st) for row in self.s.board for st in row], [2, 2])
        self.s.assert_invariants()

    def test_stack_order_and_orientation(self):
        stack = self.s.board[0][0]  # 板格 (x=0,y=0)
        bottom, top = stack
        self.assertEqual((bottom.oc, bottom.orow, bottom.face), (0, 1, "F"))
        self.assertEqual((bottom.mx, bottom.my), (1, 1))
        self.assertEqual((top.oc, top.orow, top.face), (0, 0, "B"))
        self.assertEqual((top.mx, top.my), (1, -1))

    def test_stamp_board_up_maps_to_material_down_on_back(self):
        # 用户在叠放格朝屏幕上方盖 ↑；最上层是 r=0 的反面，my=-1
        info = self.s.stamp(0, 0, 0, -1)
        self.assertEqual(info["paper_cell"], {"c": 0, "r": 0})
        self.assertEqual(info["face"], "B")
        # 板向量 (0,-1) = (mx*px, my*py) => py = (+1)：材料方向指向原纸下边
        self.assertEqual(info["material_dir"], [0, 1])
        self.assertEqual(self.s.mark_count(), 1)

        payload = self.s.payload()
        board_cell = payload["board"]["cells"][0]
        self.assertEqual(board_cell["arrows"][0]["dir"], [0, -1])  # 叠放视图仍朝上
        back_cell = payload["unfolded"]["back"]["cells"][0]  # c=0,r=0 排在最前
        self.assertEqual(back_cell["arrows"][0]["dir"], [0, 1])  # 反面归正后朝下
        front_cell = payload["unfolded"]["front"]["cells"][0]
        self.assertEqual(front_cell["arrows"], [])

    def test_undo_restores_board_but_keeps_mark(self):
        self.s.stamp(0, 0, 0, -1)
        done = self.s.undo(1)
        self.assertEqual(done, 1)
        self.assertEqual((len(self.s.board), len(self.s.board[0])), (2, 2))
        self.assertEqual(self.s.mark_count(), 1)  # 印记不随退折消失
        top00 = self.s.board[0][0][-1]
        self.assertEqual((top00.oc, top00.orow, top00.face, top00.my), (0, 0, "F", 1))
        p = self.s.payload()
        self.assertEqual(p["history"], [])
        self.assertTrue(p["unfolded"]["back"]["cells"][0]["arrows"])


class TestSingleVerticalFoldMirror(unittest.TestCase):
    """2 列 × 1 行，竖缝 k=1，左侧向右：左格 c=0 翻到 c=1 上，mx=-1，反面朝上。"""

    def setUp(self):
        self.s = PaperSession(1, 2)
        self.s.fold("v", 1, "left")

    def test_mapping(self):
        self.assertEqual(len(self.s.board[0]), 1)
        self.assertEqual(len(self.s.board), 1)
        stack = self.s.board[0][0]  # 唯一板格 x=0（归一化后）
        bottom, top = stack
        self.assertEqual((bottom.oc, bottom.orow, bottom.face), (1, 0, "F"))
        self.assertEqual((top.oc, top.orow, top.face), (0, 0, "B"))
        self.assertEqual(top.mx, -1)
        self.assertEqual(top.my, 1)

    def test_stamp_board_left_maps_material_right(self):
        # 板上 ← (dx=-1) 盖在 c=0 反面（mx=-1）=> 材料 px = mx*dx = +1（原纸右）
        info = self.s.stamp(0, 0, -1, 0)
        self.assertEqual(info["material_dir"], [1, 0])
        p = self.s.payload()
        back = p["unfolded"]["back"]["cells"][0]  # c=0,r=0
        # 反面归正左右镜像：材料右 (+1,0) -> 屏幕左 (-1,0)
        self.assertEqual(back["arrows"][0]["dir"], [-1, 0])


class TestUnequalFoldOverhang(unittest.TestCase):
    """4 行，横缝 k=3，上侧 3 行向下：新板高 max(3,1)=3。

    目标行（归一化）：旧 r=3 静止 -> y=0（与移动的 r=2 落点合并）；
    移动 r=2 -> 反射 raw=3 -> y=0；r=1 -> raw=4 -> y=1；r=0 -> raw=5 -> y=2。
    各板格深度依次为 2、1、1，总层 4。
    """

    def test_depths_and_identities(self):
        s = PaperSession(4, 1)
        s.fold("h", 3, "top")
        self.assertEqual((len(s.board), len(s.board[0])), (3, 1))
        depths = [len(st) for row in s.board for st in row]
        self.assertEqual(depths, [2, 1, 1])
        y0 = s.board[0][0]
        self.assertEqual([(L.orow, L.face) for L in y0], [(3, "F"), (2, "B")])
        self.assertEqual((s.board[1][0][-1].orow, s.board[1][0][-1].face), (1, "B"))
        self.assertEqual((s.board[2][0][-1].orow, s.board[2][0][-1].face), (0, "B"))
        s.assert_invariants()

    def test_bottom_larger_side(self):
        # 4 行，缝 k=1，下侧 3 行向上：新板高 3；移动 r=1 -> raw=1? 公式 2*1-1-1=0
        # min raw = min(静止 r=0 ->0, 移动 raw: r1->0,r2->-1,r3->-2) = -2；归一化后
        # 静止 r0 -> y=2；移动 r1 raw0 -> y=2 合并；r2 -> y=1；r3 -> y=0
        s = PaperSession(4, 1)
        s.fold("h", 1, "bottom")
        self.assertEqual((len(s.board), len(s.board[0])), (3, 1))
        self.assertEqual([len(st) for row in s.board for st in row], [1, 1, 2])
        self.assertEqual((s.board[2][0][0].orow, s.board[2][0][0].face), (0, "F"))
        self.assertEqual((s.board[2][0][-1].orow, s.board[2][0][-1].face), (1, "B"))
        s.assert_invariants()


class TestDemoScenario(unittest.TestCase):
    def test_full_demo_trace_and_final_mark(self):
        s, trace = run_demo()
        self.assertEqual(len(trace), 6)  # step 0..5
        # 第 2 帧（两道折完成）：2×2，每格 4 层
        folded = trace[2]["state"]["board"]
        self.assertEqual((folded["h"], folded["w"]), (2, 2))
        self.assertTrue(all(c["depth"] == 4 for c in folded["cells"]))
        # 第 3 帧盖印；最终会话已在第 4/5 帧逐道退完
        stamp_step = trace[3]["stamp"]
        pc = stamp_step["paper_cell"]
        face = stamp_step["face"]
        self.assertEqual(stamp_step["board_dir"], [0, -1])
        self.assertEqual(s.mark_count(), 1)

        # 最终回到 4×4 平铺
        self.assertEqual((len(s.board), len(s.board[0])), (4, 4))
        self.assertTrue(all(len(st) == 1 for row in s.board for st in row))
        self.assertTrue(all(L.face == "F" and L.mx == 1 and L.my == 1
                            for row in s.board for st in row for L in st))
        self.assertEqual(s.history, [])

        p = s.payload()
        view = p["unfolded"]["front" if face == "F" else "back"]
        cell = next(c for c in view["cells"] if c["c"] == pc["c"] and c["r"] == pc["r"])
        self.assertEqual(len(cell["arrows"]), 1)
        # 归正视图中的方向必须与盖印时板上方向经完整几何链一致
        if face == "B":
            self.assertEqual(cell["arrows"][0]["dir"],
                             [-stamp_step["material_dir"][0], stamp_step["material_dir"][1]])
        else:
            self.assertEqual(cell["arrows"][0]["dir"], stamp_step["material_dir"])

        # 轨迹每帧都带完整 state，可直接驱动网页回放
        for frame in trace:
            self.assertIn("state", frame)
            self.assertTrue(frame["state"]["board"]["cells"])


class TestRandomFoldProperties(unittest.TestCase):
    def test_random_folds_then_full_undo(self):
        rng = random.Random(20261202)
        for trial in range(60):
            rows = rng.randint(1, 10)
            cols = rng.randint(1, 10)
            s = PaperSession(rows, cols)
            marks = 0
            folds = 0
            for _ in range(rng.randint(1, 12)):
                H, W = len(s.board), len(s.board[0])
                choices = []
                if H >= 2:
                    for k in range(1, H):
                        choices += [("h", k, "top"), ("h", k, "bottom")]
                if W >= 2:
                    for k in range(1, W):
                        choices += [("v", k, "left"), ("v", k, "right")]
                if not choices:
                    break
                axis, k, side = rng.choice(choices)
                s.fold(axis, k, side)
                folds += 1
                s.assert_invariants()
                # 偶尔在随机格盖印
                if rng.random() < 0.6:
                    x = rng.randrange(len(s.board[0]))
                    y = rng.randrange(len(s.board))
                    d = rng.choice([(0, -1), (1, 0), (0, 1), (-1, 0), (1, -1), (-1, 1)])
                    s.stamp(x, y, *d)
                    marks += 1
                s.assert_invariants()

            mark_keys = sorted(s.marks.keys())
            total_marks = s.mark_count()
            self.assertEqual(total_marks, marks)

            # 全部退折：板必须逐格恢复初始身份/面/符号
            done = s.undo_all()
            self.assertEqual(done, folds)
            self.assertEqual(len(s.history), 0)
            self.assertEqual((len(s.board), len(s.board[0])), (rows, cols))
            for r in range(rows):
                for c in range(cols):
                    st = s.board[r][c]
                    self.assertEqual(len(st), 1)
                    L = st[0]
                    self.assertEqual((L.oc, L.orow, L.face, L.mx, L.my), (c, r, "F", 1, 1))
            # 印记全部保留
            self.assertEqual(s.mark_count(), marks)
            self.assertEqual(sorted(s.marks.keys()), mark_keys)
            s.assert_invariants()

    def test_undo_then_refold_different_method(self):
        """逐道退折后换一种折法：历史序号正确、不变量成立、印记保留。"""
        s = PaperSession(4, 4)
        s.fold("h", 2, "top")
        s.fold("v", 2, "left")
        s.stamp(0, 0, 0, -1)
        self.assertEqual(s.mark_count(), 1)
        # 退掉竖折，回到横折后的 4 列 × 2 行
        self.assertEqual(s.undo(1), 1)
        self.assertEqual((len(s.board), len(s.board[0])), (2, 4))
        self.assertEqual(len(s.history), 1)
        # 换折法：改在横折后的板上沿竖缝 k=1 把左侧 1 列向右折
        rec = s.fold("v", 1, "left")
        self.assertEqual(rec.seq, 2)
        self.assertEqual(len(s.history), 2)
        self.assertEqual((rec.to_w, rec.to_h), (3, 2))  # max(1,4-1)=3 列
        s.assert_invariants()
        self.assertEqual(s.mark_count(), 1)  # 印记仍在原纸面
        # 全部退完仍恢复初始
        self.assertEqual(s.undo_all(), 2)
        self.assertEqual((len(s.board), len(s.board[0])), (4, 4))
        s.assert_invariants()
        self.assertEqual(s.mark_count(), 1)

    def test_invalid_ops(self):
        s = PaperSession(3, 3)
        with self.assertRaises(PaperError):
            s.fold("h", 0, "top")
        with self.assertRaises(PaperError):
            s.fold("h", 3, "top")   # k 必须 <= H-1
        with self.assertRaises(PaperError):
            s.fold("v", 1, "top")    # axis/side 不匹配
        with self.assertRaises(PaperError):
            s.fold("x", 1, "top")
        with self.assertRaises(PaperError):
            s.stamp(5, 0, 0, -1)
        with self.assertRaises(PaperError):
            s.stamp(0, 0, 0, 0)
        with self.assertRaises(PaperError):
            s.stamp(0, 0, 2, 0)
        with self.assertRaises(PaperError):
            s.undo(0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
