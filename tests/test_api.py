"""HTTP API 测试（Flask test client）。

Flask 未安装时整个模块自动跳过——引擎自测（scripts/selftest.sh）只用
标准库；需要跑本文件时把含 Flask 的 PYTHONPATH 放在前面，例如：
    PYTHONPATH=/tmp/pylibs:/workspace python3 -m unittest tests.test_api -v
"""

import json
import unittest

try:
    from paperproof.server import create_app

    HAS_FLASK = True
except ImportError:  # 纯标准库环境（如系统 python 未装 Flask）
    HAS_FLASK = False


@unittest.skipUnless(HAS_FLASK, "当前 Python 环境未安装 Flask，跳过 API 测试")
class TestHTTPAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.testing = True
        cls.client = cls.app.test_client()

    def post(self, path, payload):
        resp = self.client.post(
            path, data=json.dumps(payload), content_type="application/json"
        )
        return resp.status_code, resp.get_json()

    def get(self, path):
        resp = self.client.get(path)
        return resp.status_code, resp.get_json()

    def test_health_reports_64_limit(self):
        status, data = self.get("/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["max_grid"], 64)

    def test_session_64_and_validation(self):
        status, data = self.post("/api/session", {"rows": 64, "cols": 64})
        self.assertEqual(status, 200, data)
        self.assertTrue(data["ok"])
        sid = data["sid"]
        state = data["state"]
        self.assertEqual((state["rows"], state["cols"]), (64, 64))
        self.assertEqual((state["board"]["w"], state["board"]["h"]), (64, 64))
        self.assertEqual(len(state["board"]["cells"]), 4096)
        self.assertEqual(len(state["unfolded"]["front"]["cells"]), 4096)
        self.assertEqual(len(state["unfolded"]["back"]["cells"]), 4096)
        # 超过新上限应 400
        status, bad = self.post("/api/session", {"rows": 65, "cols": 4})
        self.assertEqual(status, 400)
        self.assertFalse(bad["ok"])

    def test_large_fold_stamp_enumerate_undo_refold(self):
        status, data = self.post("/api/session", {"rows": 64, "cols": 64})
        sid = data["sid"]

        def fold(axis, k, side):
            st, d = self.post("/api/fold",
                              {"sid": sid, "axis": axis, "k": k, "side": side})
            self.assertEqual(st, 200, d)
            self.assertTrue(d["ok"], d)
            return d["state"]

        # 几道折把大纸收小（含不等分）
        state = fold("h", 32, "top")   # 64×64 -> 64×32
        self.assertEqual((state["board"]["w"], state["board"]["h"]), (64, 32))
        state = fold("v", 16, "left")   # 64×32 -> 48×32（不等分搭接/外伸）
        self.assertEqual((state["board"]["w"], state["board"]["h"]), (48, 32))

        # 盖印栈顶
        st, d = self.post("/api/stamp",
                          {"sid": sid, "x": 0, "y": 0, "dir": [0, -1]})
        self.assertEqual(st, 200, d)
        self.assertTrue(d["ok"], d)
        depth = d["stamp"]["depth"]
        self.assertGreaterEqual(depth, 1)

        # 新增的逐层枚举接口：自底向上，层数与 depth 一致，字段完整
        st, layers = self.get(f"/api/stack/layers?sid={sid}&x=0&y=0")
        self.assertEqual(st, 200, layers)
        self.assertTrue(layers["ok"], layers)
        self.assertEqual(layers["depth"], depth)
        self.assertEqual(len(layers["layers"]), depth)
        for i, L in enumerate(layers["layers"]):
            self.assertEqual(L["index"], i)
            self.assertIn(L["face"], ("F", "B"))
            self.assertIn(L["mx"], (-1, 1))
            self.assertIn(L["my"], (-1, 1))
            self.assertEqual(L["material_to_board"], [L["mx"], L["my"]])

        # 跳退一道后换折法
        st, d = self.post("/api/undo", {"sid": sid, "steps": 1})
        self.assertEqual(st, 200, d)
        self.assertEqual(d["undone"], 1)
        state = d["state"]
        self.assertEqual((state["board"]["w"], state["board"]["h"]), (64, 32))
        state = fold("h", 1, "bottom")
        self.assertEqual(state["fold_count"], 2)

        # 全部跳退：恢复 64×64，印记保留
        st, d = self.post("/api/undo", {"sid": sid, "steps": 10})
        self.assertEqual(st, 200, d)
        state = d["state"]
        self.assertEqual((state["board"]["w"], state["board"]["h"]), (64, 64))
        self.assertEqual(state["fold_count"], 0)
        self.assertEqual(state["mark_count"], 1)

        # 枚举越界格 -> 400
        st, bad = self.get(f"/api/stack/layers?sid={sid}&x=99&y=0")
        self.assertEqual(st, 400)
        self.assertFalse(bad["ok"])

    def test_page_and_proof_route(self):
        for path in ("/", "/proof"):
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 200)
            self.assertIn("包装方向标".encode("utf-8"), resp.data)
            self.assertIn(b"app.js", resp.data)
            # 模板把 64 上限渲染进输入框 max 与页面全局常量
            self.assertIn(b'max="64"', resp.data)
            self.assertIn(b"PAPERPROOF_MAX_GRID", resp.data)


if __name__ == "__main__":
    unittest.main(verbosity=2)
