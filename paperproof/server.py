"""Flask 应用：翻折与盖印全部在服务端引擎中完成。

运行（本地）：
    PYTHONPATH=. python3 -m paperproof.server
容器内：
    gunicorn -w 1 --threads 8 -b 0.0.0.0:8000 paperproof.server:app
"""

from __future__ import annotations

import os
import threading
import uuid
from typing import Dict, Optional, Tuple

from flask import Flask, jsonify, render_template, request

from .demo import execute as run_demo_scenario
from .engine import MAX_GRID, PaperError, PaperSession


class SessionStore:
    """内存会话表（单容器演示足够；多 worker 时需换成共享存储）。"""

    def __init__(self) -> None:
        self._sessions: Dict[str, PaperSession] = {}
        self._lock = threading.RLock()

    def create(self, rows: int, cols: int) -> Tuple[str, PaperSession]:
        sid = uuid.uuid4().hex
        session = PaperSession(rows, cols)
        with self._lock:
            self._sessions[sid] = session
        return sid, session

    def get(self, sid: Optional[str]) -> Optional[PaperSession]:
        if not sid:
            return None
        with self._lock:
            return self._sessions.get(sid)

    def reset(self, sid: Optional[str], rows: int, cols: int) -> Tuple[str, PaperSession]:
        session = PaperSession(rows, cols)
        if sid and sid in self._sessions:
            with self._lock:
                self._sessions[sid] = session
            return sid, session
        new_sid = uuid.uuid4().hex
        with self._lock:
            self._sessions[new_sid] = session
        return new_sid, session


store = SessionStore()


def create_app() -> Flask:
    app = Flask(__name__)
    app.config["JSON_AS_ASCII"] = False
    app.json.ensure_ascii = False  # 让中文错误/标签直接输出

    # ------------------------------------------------------------------ pages
    @app.get("/")
    def index():
        return render_template("index.html", max_grid=MAX_GRID)

    @app.get("/proof")
    def proof_page():
        # 试印页的显式别名
        return render_template("index.html", max_grid=MAX_GRID)

    @app.get("/api/health")
    def health():
        return jsonify({"ok": True, "service": "paperproof", "max_grid": MAX_GRID})

    # ------------------------------------------------------------------ helpers
    def _body() -> Dict:
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else {}

    def _sid(data: Dict) -> Optional[str]:
        return (
            data.get("sid")
            or request.headers.get("X-Session-Id")
            or request.cookies.get("paperproof_sid")
        )

    def _require_session(data: Dict) -> Tuple[Optional[str], Optional[PaperSession], Optional[object]]:
        sid = _sid(data)
        session = store.get(sid)
        if session is None:
            return None, None, (
                jsonify({"ok": False, "error": "会话不存在或已过期，请先调用 /api/session 新建纸张"}),
                400,
            )
        return sid, session, None

    def _session_response(sid: str, session: PaperSession, status: int = 200):
        resp = jsonify({"ok": True, "sid": sid, "state": session.payload()})
        resp.set_cookie("paperproof_sid", sid, path="/", samesite="Lax", httponly=False)
        return resp, status

    # ------------------------------------------------------------------ session
    @app.post("/api/session")
    def create_session():
        data = _body()
        try:
            rows = int(data.get("rows", 4))
            cols = int(data.get("cols", 4))
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "行数、列数必须是整数"}), 400
        try:
            sid, session = store.create(rows, cols)
        except PaperError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        return _session_response(sid, session)

    @app.post("/api/session/reset")
    def reset_session():
        data = _body()
        try:
            rows = int(data.get("rows", 4))
            cols = int(data.get("cols", 4))
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "行数、列数必须是整数"}), 400
        try:
            sid, session = store.reset(_sid(data), rows, cols)
        except PaperError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        return _session_response(sid, session)

    @app.get("/api/state")
    def get_state():
        sid = request.args.get("sid") or request.headers.get("X-Session-Id") or request.cookies.get("paperproof_sid")
        session = store.get(sid)
        if session is None:
            return jsonify({"ok": False, "error": "会话不存在或已过期"}), 404
        return jsonify({"ok": True, "sid": sid, "state": session.payload()})

    @app.get("/api/stack/layers")
    def stack_layers():
        """自底向上枚举某个叠放格栈内的每一层（原纸格 / 朝面 / 方向映射）。

        折叠与取栈顶都走惰性表达式、不展开整栈；本接口是「需要核对时」的
        显式枚举入口，返回顺序即栈自底向上的层序。
        """
        sid = request.args.get("sid") or request.headers.get("X-Session-Id") or request.cookies.get("paperproof_sid")
        session = store.get(sid)
        if session is None:
            return jsonify({"ok": False, "error": "会话不存在或已过期"}), 404
        try:
            x = int(request.args.get("x", 0))
            y = int(request.args.get("y", 0))
            layers = session.enumerate_stack(x, y)
        except (PaperError, TypeError, ValueError) as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        return jsonify(
            {
                "ok": True,
                "sid": sid,
                "x": x,
                "y": y,
                "depth": len(layers),
                "layers": [
                    {
                        "index": i,
                        "c": layer.oc,
                        "r": layer.orow,
                        "face": layer.face,
                        "mx": layer.mx,
                        "my": layer.my,
                        # 材料坐标方向 -> 板坐标方向的符号映射：B=(mx*Px, my*Py)
                        "material_to_board": [layer.mx, layer.my],
                    }
                    for i, layer in enumerate(layers)
                ],
            }
        )

    # ------------------------------------------------------------------ actions
    @app.post("/api/fold")
    def fold():
        data = _body()
        sid, session, err = _require_session(data)
        if err is not None:
            return err
        assert session is not None
        try:
            axis = str(data.get("axis", ""))
            k = int(data.get("k"))
            side = str(data.get("side", ""))
            record = session.fold(axis, k, side)
            session.check_board()  # 随折轻量校验：只核对板矩形/栈深汇总，不展开厚栈
        except (PaperError, TypeError, ValueError) as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        return jsonify(
            {
                "ok": True,
                "sid": sid,
                "state": session.payload(),
                "fold": {
                    "seq": record.seq,
                    "axis": record.axis,
                    "k": record.k,
                    "side": record.side,
                    "label": record.label,
                    "to": [record.to_w, record.to_h],
                },
            }
        )

    @app.post("/api/stamp")
    def stamp():
        data = _body()
        sid, session, err = _require_session(data)
        if err is not None:
            return err
        assert session is not None
        try:
            x = int(data.get("x"))
            y = int(data.get("y"))
            direction = data.get("dir") or data.get("direction") or [0, -1]
            if not isinstance(direction, (list, tuple)) or len(direction) != 2:
                raise PaperError("dir 必须是 [dx, dy] 两分量数组")
            dx, dy = int(direction[0]), int(direction[1])
            info = session.stamp(x, y, dx, dy)
        except (PaperError, TypeError, ValueError) as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        return jsonify({"ok": True, "sid": sid, "state": session.payload(), "stamp": info})

    @app.post("/api/undo")
    def undo():
        data = _body()
        sid, session, err = _require_session(data)
        if err is not None:
            return err
        assert session is not None
        try:
            steps = int(data.get("steps", 1))
            done = session.undo(steps)
        except (PaperError, TypeError, ValueError) as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        return jsonify({"ok": True, "sid": sid, "state": session.payload(), "undone": done})

    @app.post("/api/clear-marks")
    def clear_marks():
        data = _body()
        sid, session, err = _require_session(data)
        if err is not None:
            return err
        assert session is not None
        removed = session.clear_marks()
        return jsonify({"ok": True, "sid": sid, "state": session.payload(), "removed": removed})

    @app.post("/api/demo")
    def demo():
        """在服务端跑完整多层盖印+逐步展开剧本，返回每一步轨迹与最终状态。"""
        data = _body()
        rows = int(data.get("rows", 4)) if data.get("rows") else 4
        cols = int(data.get("cols", 4)) if data.get("cols") else 4
        try:
            session = PaperSession(rows, cols)
            _, trace = run_demo_scenario(session)
        except PaperError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        sid = uuid.uuid4().hex
        with store._lock:
            store._sessions[sid] = session
        return jsonify(
            {"ok": True, "sid": sid, "trace": trace, "state": session.payload()}
        )

    @app.errorhandler(404)
    def not_found(_exc):
        return jsonify({"ok": False, "error": "接口或页面不存在"}), 404

    @app.errorhandler(500)
    def server_error(exc):  # pragma: no cover
        return jsonify({"ok": False, "error": f"服务器内部错误：{exc}"}), 500

    return app


app = create_app()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    app.run(host="0.0.0.0", port=port, threaded=True, debug=False)
