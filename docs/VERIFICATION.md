# 完工核对与实测报告

日期：2026-12-02　环境：Debian 12 容器（Python 3.11，Node 22；本机无 Docker CLI/守护进程）

## 1. 核对范围

- 核心几何引擎 `paperproof/engine.py`（纯标准库）：折叠反射、层栈倒序、
  面别翻转、方向换算、永久印记、快照退折、不变量。
- Flask 服务 `paperproof/server.py`：会话、JSON API、页面、`/api/demo`。
- 前端 `paperproof/static/js/app.js` + `styles.css` + `templates/index.html`：
  SVG 网格、格缝选缝、八方向盖印、三视图、退折、一键演示、响应式。
- 部署：`Dockerfile`、`docker-compose.yml`、`requirements.txt`。

## 2. 自动化测试结果（全部通过）

### 2.1 引擎单元测试：15/15 OK

命令：`PYTHONPATH=/workspace python3 -m unittest discover -s tests -p 'test_*.py' -v`
完整输出：[`test_run.txt`](test_run.txt)。覆盖：

- 初始 4×4 / 1×1 / 16×16 与越界校验；
- 手算 2×2 横折（上半向下）：合并栈自底向上为
  `[原(r=1) F(+1,+1), 原(r=0) B(+1,-1)]`，栈顶身份/面/符号逐一断言；
- 同一例中「板上 ↑ 盖在 r=0 反面」换算为材料方向 `(0,+1)`（朝原纸下边），
  反面归正视图渲染为朝下；退折后板恢复、印记保留；
- 2×1 竖折镜像：板上 ← 盖在 c=0 反面（mx=-1）→ 材料方向 `(+1,0)`，
  反面归正后渲染为 `(-1,0)`；
- 不等长折法外伸：4 行 k=3 折上侧 3 行 → 新板 3 行、深度 `[2,1,1]`，
  落点身份断言；k=1 折下侧 3 行 → 深度 `[1,1,2]`；
- 演示剧本 6 帧轨迹、双折后 2×2 每格 4 层、盖印定位、两步退折后 4×4
  全部层恢复 `F/(+1,+1)` 而印记仍在；
- **60 组随机折法 + 随机盖印**（固定种子 20261202，尺寸 1–10、1–12 道折）：
  每步 `assert_invariants`（总层数=格数、每个原始格恰好出现一次、栈非空、
  符号合法），全部退折后板逐格恢复初始身份/面/符号，印记键与数量不变；
- 「退一道后换折法」：历史序号续接正确、新板尺寸正确、印记保留、全退恢复；
- 非法缝位 / 非法方向 / 越界格 / 空退折均返回 `PaperError`。

### 2.2 HTTP 端到端：RESULT: PASS

脚本 [`../scripts/demo_api.py`](../scripts/demo_api.py)（标准库 urllib，带断言），
分别对 Flask 开发服务器（:8000）与 **gunicorn 同容器命令**（:8001，
`python -m gunicorn -w 1 --threads 8 -b 0.0.0.0:8001 paperproof.server:app`）
运行，输出见 [`api_demo_run.txt`](api_demo_run.txt)（:8000 那次）。关键实测：

```
[session] 4x4
[fold] 横缝 k=2 上半向下 -> 板 4x2，各格层数 [2×8]
[fold] 竖缝 k=2 左半向右 -> 板 2x2，各格层数 [4,4,4,4]
[stamp] 叠放格(1,1) 盖 ↑ -> 原纸 第 3 行、第 2 列 的 B 面，
        material_dir=[0,-1]，depth=4
[undo 1] -> 板 4x2，剩余折痕 1，印记 1 枚
[undo 2] -> 板 4x4，剩余折痕 0，印记 1 枚
[unfold] 展开反面：原纸第 3 行第 2 列（B 面），归正后箭头朝『上』 dir=[0,-1]
[error-case] 非法缝位 -> HTTP 400 中文错误
[page] GET / -> HTTP 200，试印页内容完整；GET /proof -> 200
[demo-api] /api/demo 返回 6 帧轨迹
RESULT: PASS
```

该结果与独立手算一致（见 §3）。

### 2.3 前端交互冒烟（jsdom + 真实 app.js + 真实 Flask）：26/26 PASS

[`../scripts/frontend_smoke.js`](../scripts/frontend_smoke.js) 用 jsdom 加载真实
`index.html` 与 `app.js`，桥接 fetch 到运行中的服务，模拟：初始渲染热区数量、
选横缝→折叠条→横折→层数徽标/反面角标、选竖缝→双折 4 个 ×4 徽标、
点格盖印→计数与红色箭头与操作记录定位文案、两次退折、切反面/正面视图、
点击「一键演示」并校验最终核对文案与自动切到反面。输出 [`frontend_smoke_run.txt`](frontend_smoke_run.txt)：

```
前端冒烟：26/26 通过   （进程退出码 0）
```

### 2.4 真实 Chromium 浏览器核对：0 控制台错误

沙箱原本没有浏览器与 Docker；我下载了 Chromium for Playwright，
并用 `apt-get download` 取齐 18+ 个运行库 `.deb` 解包到 `/tmp`
（含文泉驿正黑 CJK 字体），以真实 headless Chromium 114 跑
[`/tmp/shot.js`](../scripts/frontend_smoke.js) 同构流程
（坐标级真实鼠标点击、桌面 1440×1024 与移动 390×844 + `?demo=1`），
对 gunicorn :8001 最终代码运行结果（[`playwright_run.txt`](playwright_run.txt)）：

```
initial foldBar.hidden = true
desktop console/page errors: none
mobile errors: none
shot exit=0
```

截图（本目录）：

| 文件 | 状态 |
| --- | --- |
| `shot-0-initial-desktop.png` / `shot-0-initial-fullpage.png` | 4×4 初始页全貌（方向选择器、侧栏、记录） |
| `shot-0b-seam-selected.png` | 点中横缝 k=2：红色高亮缝 + 「上侧 2 行↓/下侧 2 行↑」选择条 |
| `shot-0c-after-hfold.png` | 横折后 4×2：8 格全反面角标 + ×2 徽标，悬停读数正确 |
| `shot-1-double-fold-stamped.png` | 双折后 2×2 每格 ×4；(1,1) 最上层盖出红色 ↑ |
| `shot-2-unfolded-back.png` | **核心核对结果**：反面归正视图，箭头在第 3 行第 2 列、朝上 |
| `shot-3-unfolded-front.png` | 正面视图 0 枚印记（该印在反面），米白纸面 |
| `shot-4-grid16.png` | 16×16 = 256 格完整渲染、缝网与正角标 |
| `shot-5-mobile-demo-end.png` | 390px 移动端 `?demo=1` 自动演示结束，日志含核对结论 |

另有 jsdom 导出的关键状态 SVG 快照 `snapshot-1..5-*.svg`（标记结构可直接检查）。

过程中浏览器实测发现并修复了 3 个真实缺陷：

1. **`[hidden]` 被 `.fold-bar{display:flex}` 覆盖**，折叠选择条在初始页常显、
   按钮为空褐色块 → 增加全局 `[hidden]{display:none!important}`。
2. **缝热区在横竖交点重叠**，Playwright 真实点击缝中心时命中上层竖缝热区；
   且大 strips 依赖 DOM 顺序裁决 → 改为点击坐标经 `getScreenCTM`/viewBox
   换算后按最近缝（容差 9 单位）裁决，交点按距离择优，无布局环境回退事件目标。
3. **忙碌态期间 `render()` 把退折按钮置为 disabled 后，`setBusy(false)`
   未纠正**，真实浏览器拒绝点击「退折一步」（jsdom 手动派发事件测不出）
   → `setBusy` 结束时按 `can_undo` 直接刷新两个退折按钮的 disabled。

另把格缝虚线层级移到角标/徽标/箭头之下，避免 ×n 徽标被缝穿过；
补了内联 SVG favicon，消除唯一的 `/favicon.ico` 404 控制台噪声。

## 3. 剧本几何的独立手算核对（4×4，横 k=2 上半下折，竖 k=2 左半右折，(0,0) 盖 ↑）

- 第一道横折后板 4×2。板 `(x=0,y=0)` 栈（自底向上）：
  `[原(c=0,r=2) F(+1,+1)（静止）, 原(c=0,r=1) B(+1,-1)（r=1 反射到 y'=0，栈倒序后在顶）]`。
- 第二道竖折把板 x=0,1 两列右翻；目标新板 `(0,0)` 合并静止旧 `(x=2,y=0)` 栈与
  移动旧 `(x=1,y=0)` 倒序包，最终栈顶 = 移动包倒序后的最上层
  **原纸 (c=1, r=2) 的反面，符号 (mx,my)=(-1,+1)**。
- 盖板上方向 `(0,-1)`：材料方向 `P=(mx·0, my·-1)=(0,-1)`，即箭头指向**原纸上边**；
  印记键 `(c=1,r=2,'B')`（1-based：第 3 行第 2 列、反面）。
- 两步退折后平铺恢复正面；切反面归正视图（`screen=(-Px,Py)`）得箭头 `(0,-1)` 朝上。
- 与程序输出、HTTP 脚本断言、Chromium 截图三方一致（见 `shot-2-unfolded-back.png`）。

物理含义正是题目要核对的结论：**四层叠放时在左上角盖的 ↑，展开后位于原纸
第 3 行第 2 列的反面；把反面按原纸上边朝上归正后，箭头仍然朝向上边。**

## 4. Docker Compose 状态（如实说明）

- `docker-compose.yml` / `Dockerfile` 已写好并用 PyYAML 解析通过
  （服务 `paperproof`，端口 `8000:8000`，构建上下文 `.`，健康检查 `/api/health`）。
- 本沙箱内**没有 docker / podman / nerdctl 二进制，也没有 `/var/run/docker.sock`**，
  因此无法在此实际执行 `docker compose up --build`；未伪造该结果。
- 已在本机用与 Dockerfile `CMD` 等价的 gunicorn 命令（1 worker、8 threads、
  `paperproof.server:app`、`0.0.0.0:8000/8001`）启动并通过全部 HTTP + 浏览器验证；
  `requirements.txt` 锁定 `Flask==3.1.3`（本机实测版本）与 `gunicorn==23.0.0`。
  在具备 Docker 的环境执行 `docker compose up --build` 即可复现
  `http://localhost:8000` 试印页。

## 5. 未完成项 / 已知限制

1. 未在本沙箱真正运行 `docker compose`（缺容器运行时）；Compose 文件仅做了
   语法/配置校验，容器内构建与启动需在有 Docker 的环境确认（命令与 gunicorn
   实测路径一致，风险低）。
2. 会话与折痕/印记只存进程内存，Compose 固定 1 worker；服务重启或多副本不保留。
3. 方向支持八方向符号箭头，不支持任意角度/自定义图形/多色印章；同一格面可多枚叠印。
4. 折叠限定为当前板的整行/整列格缝、整侧矩形 180° 翻面（覆盖题目描述的全部操作，
   含不等分折法的搭接/外伸）；不支持斜折或局部自由折。
5. 前端自动化依赖 jsdom/Playwright（验证用，不在运行时依赖中）；
   运行时前端零依赖、无 CDN，容器镜像只装 Python 依赖。
