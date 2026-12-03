# 包装方向标 · 翻折盖印试印台（Flask）

包装打样员核对纸包方向标的工具：在一张至多 **64×64 格**的纸上，
点击横/竖格缝、选择一侧翻面叠到另一侧（已有多层随之倒序），
折好后选择箭头方向、点击格子盖印——**只盖最上层朝上的一面**；
已盖箭头永久留在原纸格的某一面上，随翻折一起转动；
叠放时只显示最上层露在外面的印记；可逐道退折、历史跳退、换折法，
并可在「展开·正面 / 展开·反面」两个归正视图中核对印记落在哪一面、朝哪边
（两面都让**原纸上边朝上**，反面视图左右镜像归正）。

> 翻折引擎已改为**惰性层栈表达式**：折一道只在板格粒度构造栈节点，
> 不再遍历/复制厚叠层里的整栈纸层；取栈顶/按层号取层只沿表达式脊求值，
> 需要核对时才自底向上枚举每层的原纸格、朝面与方向映射。
> 64×64 大纸折到 2×2（每格 1024 层）后再折一道，实测中位耗时约 0.019 ms
> （改造前物化实现约 91 ms，且每折复制约 2× 总格数的 Layer），
> 详见 [`docs/REFACTOR_REPORT_2026-12-03.md`](docs/REFACTOR_REPORT_2026-12-03.md)
> 与 `scripts/bench_fold.py`。

## 快速启动（Docker Compose，推荐）

```bash
docker compose up --build
# 浏览器打开 http://localhost:8000
```

`docker-compose.yml` 构建 `Dockerfile`（python:3.12-slim + Flask + gunicorn，
单 worker / 8 线程以保证进程内会话一致），映射 `8000:8000`，
带 `/api/health` 健康检查。停止：`docker compose down`。

> 本仓库的开发/验证沙箱始终没有 Docker CLI/守护进程（无 `/var/run/docker.sock`，
> 非 root 且用户命名空间被禁，无法起 rootless daemon），因此 Compose 未能在该
> 沙箱内实际执行；已用与容器 `CMD` 完全相同的 gunicorn 命令
> （`gunicorn --workers 1 --threads 8 --timeout 60 --bind 0.0.0.0:8000 paperproof.server:app`，
> 依赖按 `requirements.txt` 锁定版本安装），并从只含 `paperproof/` 的干净副本
> （等价于 Dockerfile 的 `COPY paperproof /app/paperproof`）启动，完整跑通
> 27 项自动化测试、4×4 HTTP 演示、64×64 大纸试折/盖印/跳退/换折全流程与
> 26 项 jsdom 前端冒烟。详见 `docs/REFACTOR_REPORT_2026-12-03.md`。
> 在有 Docker 的环境执行 `docker compose up --build` 即可复现 `http://localhost:8000`。

## 本地直接运行（无 Docker）

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
PYTHONPATH=. python3 -m paperproof.server
# 打开 http://localhost:8000
```

也可以用 gunicorn（与容器一致）：

```bash
gunicorn --workers 1 --threads 8 --bind 0.0.0.0:8000 paperproof.server:app
```

页面 URL 支持 `?demo=1`：打开后自动播放「4×4 双折 → 四层盖印 → 两步展开 → 反面核对」
演示；也可以点右上角红色按钮手动播放同一剧本。

## 页面操作

1. **纸张规格**：输入行数/列数（1–64）或点 4×4 / 8×8 / 16×16 / 32×32 / 64×64
   预设，「新建纸张」。64×64 初始渲染为可滚动的大网格（SVG 按可读格宽自适应，
   坐标换算仍以 viewBox 为准）；折到小板后画面自动回到大格。
2. **选缝折叠**：在「叠放操作视图」点击琥珀色虚线格缝（热区按坐标裁决，
   横竖缝交点不会误选），折叠条中选择：
   - 横缝：`上侧 k 行 ↓ 向下叠` 或 `下侧 (H-k) 行 ↑ 向上叠`；
   - 竖缝：`左侧 k 列 → 向右叠` 或 `右侧 (W-k) 列 ← 向左叠`。
   被翻纸包中每个栈整体**倒序**、各层翻面（正↔反）、方向符号按反射变换，
   然后整包叠到目标栈上方。不等长折法（如 4 行在第 3 条横缝折上侧 3 行）
   会正确产生搭接与外伸，折后板尺寸沿折轴为 `max(k, 边长-k)`，始终为完整矩形。
3. **盖印**：在方向盘选 8 个方向之一（默认 ↑），点击叠放格。
   服务端解析该格栈顶 `stack[-1]`，把板坐标方向按该层朝向**反变换回原纸材料坐标**，
   把箭头记到 `(原始列, 原始行, 当前朝上物理面)` 上。
   同格可多次盖印（多枚箭头）；「清空印记」可重置。
4. **退折 / 换折法**：「↩ 退折一步」逐道回退；「全部展开」一次回退；
   历史列表每条有「退到此道前」。退折只恢复叠放几何快照，**不擦除印记**；
   回退后可点另一条缝尝试不同折法。
5. **展开核对**：切到「展开·正面」「展开·反面」（只读核对视图，不改变折叠状态）：
   - 正面：原纸第 1 行在上方，箭头方向即原纸正面方向；
   - 反面：同样原纸上边朝上，原纸左右与正面镜像，箭头按 `(-dx, dy)` 归正绘制；
   - 视图带行列坐标与「▲ 原纸上边（视图中朝上）」标注。
6. 悬停格子可读到该格层数、最上层对应的原始格与正/反面、可见箭头数。

## 实现结构

```
paperproof/
  engine.py          # 纯标准库几何引擎（惰性层栈版）：Stack 表达式节点、Layer/PaperSession、
                     #   折叠、盖印、逐层枚举、payload、轻量结构校验与完整不变量自检
  engine_legacy.py   # 改造前物化栈实现的参考副本（仅放宽上限+工作量计数器），供 bench 差分对照
  demo.py            # 一键演示剧本（服务端 / 命令行 / 网页共用同一条引擎路径）
  server.py          # Flask 应用：SessionStore + JSON API + 页面路由 + /api/demo + /api/stack/layers
  templates/index.html
  static/css/styles.css
  static/js/app.js   # 原生 JS + SVG 渲染、事件、演示播放（无前端依赖/CDN）
tests/test_engine.py        # 15 个原有用例：手算小例子、不等折、演示剧本、60 组随机折法性质
tests/test_lazy_engine.py   # 8 个新用例：惰性栈协议、零 Layer 复制保证、64×64 厚栈、
                            #   40 组随机 + 16/32/64 大纸与 legacy 逐层层状态差分
tests/test_api.py           # 4 个 Flask test-client 用例（无 Flask 时自动跳过）
scripts/demo_api.py         # 标准库 urllib 的端到端 HTTP 演示/断言（4×4 剧本）
scripts/trial_large.py      # 64×64 大纸十折→盖印→枚举核对→跳退 6 道→中途换折→再盖印→全退
scripts/bench_fold.py       # 改造前后工作量/取层用时基准（同板尺寸、不同厚度纸样 + 差分核对）
scripts/frontend_smoke.js   # jsdom 驱动真实 app.js 的 26 项交互冒烟
scripts/snapshot_svg.js     # 从真实渲染导出关键状态 SVG
Dockerfile / docker-compose.yml / requirements.txt
docs/                # 实测记录、基准输出、测试输出、浏览器截图与 SVG 快照
```

### 几何模型要点

- 原纸材料坐标 `P=(px,py)`：`px` 沿原始列向右，`py` 沿原始行向下（朝原纸下边）；
  箭头方向以符号向量 `(dx,dy)` 永久保存在 `(c,r,face)`。
- 叠放板坐标 `B=(bx,by)`：屏幕向右/向下；`board[y][x]` 是自底向上的**惰性层栈**
  （`Stack` 表达式节点，兼容 `len/[i]/[-1]/迭代/解包` 协议）。
- 每层记录 `(oc, orow, face, mx, my)`，其中 `B = (mx·Px, my·Py)`，
  折缝均为轴对齐 180° 翻面，故 `mx,my ∈ {+1,-1}`：
  - 横折：落点 `y' = 2k-1-y`，`my` 取反，`face` 翻转，移动栈倒序后上叠；
  - 竖折：落点 `x' = 2k-1-x`，`mx` 取反，其余对称。
- **惰性栈表达式**：`LeafStack`（原始层）/ `ConcatStack(a,b)`（两段首尾相接，
  静止段在下、被翻包在上）/ `FlipStack(source,axis)`（源栈倒序 + 每层面变换，
  构造时不遍历源栈）。`depth` 构造即知（O(1)）；`top()/bottom()/layer_at(i)`
  沿表达式脊用折轴奇偶合成结果，代价 O(折痕链长)、与栈厚无关，**不展开整栈**；
  `iter_layers()` / `PaperSession.enumerate_stack(x,y)` 才自底向上逐层求值。
- 盖印时取栈顶并用 `P = (mx·bx, my·by)`（符号矩阵逆为自身）把画面方向写回材料坐标。
- 反面归正视图固定 `B_screen = (-Px, Py)`，保证原纸上边朝上。
- 栈节点不可变，每次折前只**浅拷贝板网格**（一行 `Stack` 引用）作为快照入历史，
  新旧板安全共享节点；退折/历史跳退即恢复对应网格，退到中途换折法时每层状态
  由表达式重新求值，与物化实现逐层层状态差分一致。
- 随折 HTTP 校验走 O(当前板格数) 的 `check_board()`（矩形/非空/深度和=格数，
  不展开厚栈）；完整逐层恒等核对 `assert_invariants()`（`Σ 栈层数 = rows×cols`、
  每个原始格恰好出现一次）由单元测试与演示剧本调用。

## HTTP API（JSON）

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/health` | 健康检查 |
| `POST /api/session` | `{rows,cols}` → `{sid,state}`（同时写 Cookie） |
| `POST /api/session/reset` | 重置（可带已有 `sid`） |
| `GET /api/state?sid=` | 取当前完整渲染状态 |
| `POST /api/fold` | `{sid,axis:"h"|"v",k,side}`；h: `top/bottom`，v: `left/right` |
| `POST /api/stamp` | `{sid,x,y,dir:[dx,dy]}`（八方向符号向量） |
| `POST /api/undo` | `{sid,steps?}` 逐道退折（历史列表「退到此道前」传 `剩余道数`） |
| `GET /api/stack/layers?sid=&x=&y=` | 自底向上枚举某板格栈的每一层：`{index,c,r,face,mx,my,material_to_board}`（显式展开入口；折叠/取顶不走它） |
| `POST /api/clear-marks` | 清空全部印记 |
| `POST /api/demo` | 服务端跑完整剧本，返回 6 帧 trace（每帧含 state） |

`sid` 可放在 JSON `sid` 字段、`X-Session-Id` 头或 `paperproof_sid` Cookie。
错误返回 HTTP 400 与 `{ok:false,error:"中文原因"}`。`GET /` 与 `GET /proof`
都返回试印页。

## 自检与实测

```bash
# 全部自动化测试（27 项：15 原有引擎 + 8 惰性/差分 + 4 Flask API；
#   系统 Python 无 Flask 时 test_api 自动 skip，引擎测试纯标准库）
PYTHONPATH=/workspace python3 -m unittest discover -s tests -p 'test_*.py' -v
bash scripts/selftest.sh

# 改造前后工作量 / 取层用时基准（同 2×2 板、厚度 16/64/256/1024）
PYTHONPATH=/workspace python3 scripts/bench_fold.py --json docs/bench_fold_results.json

# 启动服务（docker compose up --build，或下面的 gunicorn 等价命令）后：
python3 scripts/demo_api.py      http://127.0.0.1:8000   # 4×4 端到端断言
python3 scripts/trial_large.py   http://127.0.0.1:8000   # 64×64 大纸全流程 33 项断言

# 前端 jsdom 冒烟（需先在任意目录 npm install jsdom）
NODE_PATH=/tmp/jsdomtest/node_modules node scripts/frontend_smoke.js http://127.0.0.1:8000
```

2026-12-03 改造后的实测结论（完整日志见 `docs/`）：

- 自动化：**27/27 OK**（无 Flask 的裸环境 23 项引擎测试全过、4 项 API 跳过）；
  jsdom 前端冒烟 **26/26**；`demo_api.py` 与 `trial_large.py` 均 `RESULT: PASS`
  （大纸脚本 33 项断言，含全板 4096 原纸格逐层枚举唯一覆盖）。
- 基准：64×64 等分折到 2×2（每格 1024 层）后再折一道，旧物化实现中位
  **91.4 ms**、每折物化 8192 个 Layer 对象（4096 克隆 + 4096 快照 deepcopy）；
  新惰性引擎 **0.019 ms**、折叠路径构造 **0** 个 Layer、只建 4 个栈节点 +
  浅拷贝 4 个网格引用（约 **4.7×10³ 倍**，且优势随厚度线性扩大）。
  栈顶/按层号取中为 µs 级且不随栈厚增长（只沿折痕表达式脊）；全枚举仍是
  O(层数) 的显式路径，两引擎校验和与逐层签名完全一致。
- 4×4 经典剧本的几何结论与改造前完全一致（盖印落在原纸第 3 行第 2 列反面、
  归正后箭头朝上），现有 HTTP/前端断言零修改通过（仅尺寸上限用例按 64 更新）。

历史实测与浏览器截图见 [`docs/VERIFICATION.md`](docs/VERIFICATION.md)；
本次改造的完整核对报告见
[`docs/REFACTOR_REPORT_2026-12-03.md`](docs/REFACTOR_REPORT_2026-12-03.md)。

## 已知边界 / 未完成项

- 会话保存在单进程内存中；Compose 固定 1 worker。多副本/重启会丢会话
  （印记与折痕不持久化到磁盘/数据库）。
- 箭头为八方向符号箭头；未做任意角度、文字或多颜色印章。
- 折法限定为沿当前板整行/整列格缝、把整侧矩形翻面（与题目「点格缝选一侧」一致）；
  不支持斜折、局部折、折痕位置脱离整数格缝。
- 本沙箱无 Docker CLI/守护进程、非 root 且用户命名空间被禁（`unshare -Ur`
  Operation not permitted），`docker compose up --build` 无法在此实际执行；
  Compose/Dockerfile 已做 YAML 与指令核对，并用锁定依赖 + 容器 `CMD` 等价的
  gunicorn（含只拷贝 `paperproof/` 的干净副本）完成全部运行验证。
  在带 Docker 的环境执行 Compose 即可直接复现。
- 大网格（64×64）首次 `POST /api/session` 与每次 fold/stamp 响应都携带完整
  `unfolded` 双视图（8192 个原纸格单元，约 1–2 MB JSON），HTTP 层约 35–120 ms；
  这是原有 API 契约（前端切展开视图需要），本次优化的是服务端折叠几何本身。
  若后续要进一步降载荷，可把 unfolded 改为按需端点（当前未做，以保持 API 兼容）。
- 取单层的惰性解析沿折痕表达式脊（最多约 `rows+cols` 级）求值，µs 级；
  未对栈顶/栈底做记忆化缓存（当前每次请求每格至多取一次栈顶，无瓶颈）。
- 未在本轮重新跑真实 Chromium 截图（沙箱无浏览器且无 root 装依赖）；
  前端交互由 jsdom 加载真实 `index.html`+`app.js` 的 26 项冒烟覆盖，
  上一轮的 Chromium 截图与 SVG 快照（`docs/shot-*`、`docs/snapshot-*`）
  对应未变的 4×4 几何与渲染规则。
