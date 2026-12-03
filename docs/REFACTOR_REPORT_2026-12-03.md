# 翻折引擎惰性化 + 64×64 试印页 —— 完工核对与实测报告

日期：2026-12-03　环境：Debian 12 沙箱（Python 3.11.2、Node 22；无 Docker 守护进程、非 root、用户命名空间被禁）

本次任务针对题面的核心痛点：**纸包折到只剩几格、每格叠了上千层时，再折一道仍要把厚叠层整体复制并逐层翻转**。
做法是把引擎的「物化层栈」改为**不可变惰性栈表达式**，并把试印页纸格上限从 16×16 放宽到 64×64。
所有原有 API 与页面操作契约保持不变。

---

## 1. 题面要求与落实对照

| 题面要求 | 落实情况 |
| --- | --- |
| 上限放宽到 64×64 | `engine.MAX_GRID = 64`；服务端 `/api/health` 与页面 `max="64"`；前端校验/启动钳制改用注入的 `PAPERPROOF_MAX_GRID`；新增 32×32、64×64 预设 |
| 翻折不得遍历/复制多层叠放格的整栈 | 折一道只构造板格粒度的 `ConcatStack/FlipStack` 节点 + 浅拷贝板网格；基准实测折叠路径构造 **0** 个 `Layer`（计数器断言） |
| 随折校验也不得展开整栈 | HTTP 折叠后改调 O(当前板格数) 的 `session.check_board()`（矩形/非空/深度和=格数）；完整逐层 `assert_invariants()` 保留给单测/剧本 |
| 取栈顶/按层号取层不得先展开整栈 | `Stack.top()/bottom()/layer_at(i)/stack[-1]/stack[i]` 沿表达式脊用折轴奇偶直接合成单层，O(折痕链长)，与栈厚无关 |
| 需要时仍能自底向上枚举每层原纸格、朝面、方向映射 | `Stack.iter_layers()`、`PaperSession.enumerate_stack(x,y)`/`iter_cell_layers()`；新增 `GET /api/stack/layers`；枚举为显式 O(层数) 路径 |
| 不等长折搭接/外伸、逐道退折、历史跳退照旧 | 几何映射公式与板尺寸规则未变；快照改为不可变节点共享的浅网格；现有 15 个引擎测试（含 4 行 k=3/k=1 不等折）原样通过 |
| 退到中途换折法每层状态准确 | 新增 40 组随机差分 + 16/32/64 大纸「盖印→跳退→换折→全退」与改造前 `engine_legacy` 逐格逐层签名比对，全部一致；HTTP 大纸脚本逐格枚举 208 个栈核对总层 4096 |
| 盖印始终留在原纸面；叠放图/展开图按原规则；兼容 API | 印记键仍是 `(oc,orow,face)`；payload 结构与字段不变；`/api/fold|stamp|undo|...` 行为不变；4×4 经典剧本结果与历史手算/截图三方一致；jsdom 26/26 |
| 同板尺寸、不同厚度纸样对比工作量与取层用时 | `scripts/bench_fold.py`：n=8/16/32/64 等分减半到**相同 2×2 板**，每格厚度 16/64/256/1024；输出工作量计数、折叠耗时、取层/枚举耗时、两引擎校验和 |
| Docker Compose 启动试印页并试折大纸/盖印/跳退再折 | Compose 文件与 Dockerfile 静态核对通过；沙箱无运行时无法真正 `compose up`（如实说明）；用与 `CMD` 完全相同的 gunicorn 命令、从只含 `paperproof/` 的干净副本在 8001 启动，跑通全部大纸流程；另在 8000 跑主验证 |
| 收尾核对、关键自测、写明完成/实测/未完成 | 本报告 + 刷新的 `docs/test_run.txt`、`docs/selftest_run.txt`、`docs/bench_fold_run.txt`/`.json`、`docs/api_demo_run*.txt`、`docs/trial_large_run*.txt`、`docs/frontend_smoke_run.txt` |

---

## 2. 改造后的引擎模型（`paperproof/engine.py`）

旧模型：`board[y][x]` 是真实 `List[Layer]`。每次 `fold()` 先 `copy.deepcopy(board)`
（复制全部 `rows*cols` 个 Layer），再把静止侧每层 `clone`、把被翻侧整栈
`reversed` 后逐层 `clone`+翻面+反射。**每折一道的 Layer 物化量恒为 O(rows×cols)**，
与当前板还剩几格、栈有多厚无关——64×64 折到 2×2 后再折一道，仍要处理 4096 层。

新模型：`board[y][x]` 是不可变栈表达式 `Stack`：

* `LeafStack(layer)`：初始每个原纸格一个原始层（全会话唯一身份）；
* `ConcatStack(a, b)`：自底向上先 `a` 后 `b`（折叠时静止栈在下、被翻包在上），
  `depth = a.depth + b.depth`；
* `FlipStack(source, axis)`：表示源栈**倒序**且每层施加一次折变换
  （h：`my` 取反 + `F↔B`；v：`mx` 取反 + `F↔B`），构造时不遍历源栈，
  `depth = source.depth`。

关键操作的复杂度：

* **折叠**：按行/列映射建新版网格，每个目标格至多 new 一个 `Concat`+一个 `Flip`
  （静止-only 直接共享旧节点，外伸-only 只包一个 `Flip`）；快照是 `[row[:] for row in board]`
  的网格浅拷贝。折叠路径不调用任何层求值，`Layer` 构造数为 0（有测试计数断言）。
* **取单层**：`_resolve_index` 沿表达式脊下降，Concat 按深度选段、Flip 做
  `i -> depth-1-i` 倒序映射并累计横/竖折奇偶；最后用 `_compose_leaf` 把累计变换
  一次合成到叶子，只构造 **1 个** Layer。代价 O(表达式脊长 ≤ 折痕数 ≤ rows+cols)。
* **枚举**：`_walk_layers(node, reverse, ph, pv)` 一次递归遍历表达式树，按方向
  产出每层求值结果，每个叶子只构造一个 Layer；顺序经差分测试与旧实现严格一致。
* **退折/跳退**：`FoldRecord.snapshot` 即折前网格浅拷贝；节点不可变，旧板/新板/
  历史快照安全共享同一批节点。`undo(steps)` 逐道弹记录、恢复对应网格、续接
  `fold_seq` 的逻辑与旧版完全相同，因此「退到此道前」（前端传 `历史末序号-h.seq+1`）
  与退到中途换折法的行为不变。
* **校验分层**：`check_board()` 是 HTTP 折叠后的随折轻量校验（O(板格数)）；
  `assert_invariants()` 仍做完整逐层枚举（总数、原始格唯一、符号/面合法），
  由 `tests/` 与 `demo.py` 每帧调用。

兼容性：`Stack` 实现了 `__len__/__getitem__`（int/负索引/slice）/`__iter__`，
所以现有测试里的 `len(stack)`、`stack[0]`、`stack[-1]`、`bottom, top = stack`、
`for layer in stack` 全部原样工作；`Layer` 数据字段与 `clone/material_to_board/
board_to_material` 不变；`payload()` 的 JSON 结构（board/unfolded/history/...）
与所有 HTTP 端点响应字段不变，仅新增只读端点 `GET /api/stack/layers`。

改造前实现完整保留在 **`paperproof/engine_legacy.py`**（算法逐行保持，仅把
`MAX_GRID` 同步放宽到 64 以便同纸样对比，并加 `session.work` 工作量计数器），
基准与差分测试直接 import 它作为「改造前」参照。

前端配套（`static/js/app.js`、`templates/index.html`、`static/css/styles.css`）：

* 模板注入 `window.PAPERPROOF_MAX_GRID = {{ max_grid }}`（=64），app.js 的
  新建校验与 URL 参数钳制改用该常量（无注入时回退 64）；侧栏新增 32×32、64×64 预设。
* `fitSvgCss(cols)` 按 `max(720, cols*20)px` 设定 SVG CSS 宽度（只改样式、
  不动 viewBox，坐标换算仍以 viewBox 格单位为准）：小纸保持约 720px 大格，
  64 列时约 1280px 宽、每格约 20px，由 `.board-scroll{overflow:auto}` 滚动；
  同时把滚动容器从 flex 居中改为块级 + SVG `margin:0 auto`，避免溢出时起点不可达。
  jsdom 冒烟断言的 viewBox 字符串（224×224 / 224×112 / 112×112 / 288×282）全部不变。

---

## 3. 自动化测试结果

命令：`PYTHONPATH=/tmp/pylibs:/workspace python3 -m unittest discover -s tests -p 'test_*.py' -v`
（Flask 3.1.3 装在 `/tmp/pylibs`，仅为跑 API 测试；引擎本身纯标准库）
输出存档：[`test_run.txt`](test_run.txt)。

```
Ran 27 tests in 3.397s
OK
```

构成：

* `tests/test_engine.py`：**15/15** 原有用例（尺寸上限用例按新限制改为
  64×64 通过、65 越界；手算 2×2 横/竖折、不等折外伸、演示剧本、60 组随机
  折法+盖印+全退恢复、退中途换折法、非法操作）——全部在新惰性引擎上零修改通过
  （除上限断言数值外）。
* `tests/test_lazy_engine.py`：**8/8** 新用例：
  - 2×2 手算栈协议（Concat 类型、解包、`top()==[-1]`、枚举 API）；
  - 64×64 减半到 2×2（1024 层/格）后按层号取 0/1/511/512/1023/-1/-512
    与全枚举逐一相等；
  - **折叠 + `check_board()` 期间 `Layer.__init__` 计数为 0**，取栈顶后才 >0；
  - 快照为网格浅拷贝、栈节点共享、退折恢复同一 Leaf 对象；
  - **40 组固定种子随机操作序列**（折/退/盖印混合）新引擎 vs `engine_legacy`
    每步整板逐层签名 + 印记签名一致；
  - 剧本式不等折 + 跳退 + 换折差分；
  - **16/32/64 大纸**减半到 2×2 → 盖印 → 跳退 3 道 → 换两种折法 → 全退，
    两引擎签名/印记全程一致；
  - 64×64 试折（含 v k=16 不等分）、盖印、跳退换折、全退、payload 4096+4096 展开格。
* `tests/test_api.py`：**4/4** Flask test-client 用例（health=64、64 会话与
  65 拒绝、大纸 fold/stamp/`/api/stack/layers`/undo/换折/全退、`/` 与 `/proof`
  渲染 `max="64"` 与 `PAPERPROOF_MAX_GRID`）。

裸标准库环境（`bash scripts/selftest.sh`，系统 Python 无 Flask）存档
[`selftest_run.txt`](selftest_run.txt)：

```
Ran 27 tests in 2.462s
OK (skipped=4)      # 4 个 Flask API 用例自动跳过；23 个引擎用例全过
OK: 全部引擎测试通过。
```

---

## 4. 改造前后几何工作量与取层用时对比

脚本：[`../scripts/bench_fold.py`](../scripts/bench_fold.py)（纯标准库，
同时 import 新旧两个引擎）。输出：[`bench_fold_run.txt`](bench_fold_run.txt)、
原始 JSON [`bench_fold_results.json`](bench_fold_results.json)。

**纸样选择（满足「当前板尺寸相同、叠层厚度不同」）**：n×n 原纸
（n = 8/16/32/64）执行完全相同的等分减半序列（横折减半到底、再竖折减半到底），
都到达 **2×2 板**；每格厚度 D = n²/4 = **16 / 64 / 256 / 1024**（厚度差 64 倍）。
每个纸样先做两引擎逐层签名差分（含盖印、退 2 道、换折），全部一致后才计时。
关键测量动作：在已到达的 2×2 厚板上**再折一道** `h k=1 top`（→2×1），
21 次重复取中位（每次折后 undo 复位；旧实现计时含折前 deepcopy 快照）。

### 4.1 几何折叠工作量（每道关键折）

| 引擎 | n | 每格层 D | 折一道中位 ms | 显式克隆 Layer | 其中翻转 | 快照复制 Layer | 新建栈节点 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| 旧·物化栈 | 8 | 16 | 1.411 | 64 | 32 | 64 | —（全是 list） |
| 新·惰性栈 | 8 | 16 | **0.020** | **0** | 0 | 0（浅拷贝 4 个网格引用） | 4 |
| 旧·物化栈 | 16 | 64 | 5.658 | 256 | 128 | 256 | — |
| 新·惰性栈 | 16 | 64 | **0.019** | **0** | 0 | 4 引用 | 4 |
| 旧·物化栈 | 32 | 256 | 22.769 | 1024 | 512 | 1024 | — |
| 新·惰性栈 | 32 | 256 | **0.019** | **0** | 0 | 4 引用 | 4 |
| 旧·物化栈 | 64 | 1024 | **92.218** | 4096 | 2048 | 4096 | — |
| 新·惰性栈 | 64 | 1024 | **0.020** | **0** | 0 | 4 引用 | 4 |

折叠中位提速：**69× / 291× / 1177× / 4727×**（随厚度线性扩大）。
旧实现这一道折共物化 `克隆数 + deepcopy 数 = 2N` 个 Layer（n=64 时 8192 个）；
新实现与厚度完全无关，固定为 4 个表达式节点（2 个目标格各 1 Concat+1 Flip）
加 4 个网格引用。脚本内对新引擎折叠路径临时打 Layer 构造计数，断言为 0。

### 4.2 取层用时（2×2 板 (0,0) 栈；同机单次测量，10 万/5 万次循环）

| 引擎 | n / D | 栈顶 ns/次 | 按层号取中间层 ns/次 | 全枚举中位 ms（层数） | 两引擎校验和 |
| --- | --- | ---: | ---: | ---: | ---: |
| 旧 list | 8 / 16 | 384.9 | 351.9 | 0.000（16） | 985902120 |
| 新惰性 | 8 / 16 | 4937.4 | 5369.4 | 0.068（16） | 985902120 |
| 旧 list | 16 / 64 | 392.8 | 356.4 | 0.001（64） | 1865846944 |
| 新惰性 | 16 / 64 | 5661.5 | 6044.6 | 0.273（64） | 1865846944 |
| 旧 list | 32 / 256 | 388.7 | 356.1 | 0.002（256） | 3881431680 |
| 新惰性 | 32 / 256 | 6462.5 | 6920.0 | 1.308（256） | 3881431680 |
| 旧 list | 64 / 1024 | 386.6 | 352.4 | 0.005（1024） | 2156907008 |
| 新惰性 | 64 / 1024 | 7210.6 | 7581.1 | 5.150（1024） | 2156907008 |

解读（如实说明权衡）：

* 旧实现 `stack[-1]`/`stack[i]` 是 ~0.35–0.39 µs 的 list 索引，看似更快——
  但那是因为**每一道折都已把整栈物化/复制预付过成本**（即 4.1 中 92 ms/折）。
* 新引擎取单层是 µs 级（约 5–8 µs），且**不随栈厚 D 增长**（D 从 16→1024
  涨 64 倍，栈顶仅 4.9→7.2 µs，小幅增长来自折痕表达式脊变长 log₂n 级）；
  一次盖印/一次 payload 每格只取一次栈顶，该开销相对 HTTP/JSON 可忽略。
* 全枚举是题面保留的显式核对路径，复杂度 O(层数 × 每叶合成)，n=64 单栈
  1024 层中位 5.15 ms；经 HTTP 枚举全部 4 个栈 + 换折后 208 个栈也都在
  脚本超时内顺利完成。两引擎每档枚举校验和完全相同，证明惰性求值顺序与状态无误。

---

## 5. Docker Compose 与试印页实测

### 5.1 环境事实（不伪造）

本沙箱内：`docker`/`docker-compose`/`podman`/`nerdctl` 等二进制均不存在；
无 `/var/run/docker.sock` 或其他容器 socket；当前用户 uid=1001、无 sudo、
`/usr/bin` 与 apt 目录不可写；`unshare -Ur id` 返回
`Operation not permitted`（用户命名空间被禁），因此也无法跑 rootless dockerd。
结论：**此环境无法真正执行 `docker compose up --build`**——这是运行时缺失，
不是 Compose 配置问题（与上一轮 `docs/VERIFICATION.md` 记录的限制相同）。

已做的 Compose/镜像核对：

* `docker-compose.yml` 用 PyYAML 解析通过：服务 `paperproof`，
  `build: {context: ., dockerfile: Dockerfile}`，`image: paperproof-direction-proof:latest`，
  端口 `8000:8000`，`restart: unless-stopped`，环境 `PORT=8000`；
* `Dockerfile` 关键指令逐项核对：`python:3.12-slim`、先装
  `requirements.txt`（锁定 `Flask==3.1.3`、`gunicorn==23.0.0`）、
  `COPY paperproof /app/paperproof`、`EXPOSE 8000`、`HEALTHCHECK` 打
  `/api/health`、`CMD ["gunicorn","--workers","1","--threads","8",
  "--timeout","60","--bind","0.0.0.0:8000","paperproof.server:app"]`；
* 锁定依赖已在本机 `/tmp/pylibs` 按同版本实际安装并运行；
* 曾尝试下载独立 Compose v2 二进制做 `compose config` 真解析，GitHub 下载
  超时未完成（不影响结论：文件为标准极简 Compose）。

### 5.2 容器等价运行（与 Dockerfile CMD 同路径）

* 主验证实例：在 `/workspace` 用
  `PYTHONPATH=/tmp/pylibs:/workspace python3 -m gunicorn --workers 1 --threads 8
  --timeout 60 --bind 0.0.0.0:8000 paperproof.server:app` 启动（:8000）。
* 容器等价实例：`rm -rf /tmp/approot && mkdir /tmp/approot && cp -r
  /workspace/paperproof /tmp/approot/paperproof`（剔除 `__pycache__`，
  与镜像里 `COPY paperproof` 只含包代码一致；`.dockerignore` 同时排除
  tests/scripts/docs/`*.md`/`__pycache__`），在 `/tmp/approot` 下用**同一 gunicorn
  参数**绑 :8001 启动，`/api/health` 返回 `{"ok":true,"service":"paperproof",
  "max_grid":64}`。
* 对 :8001（干净副本）运行 `scripts/demo_api.py` → `RESULT: PASS`
  （[`api_demo_run_8001.txt`](api_demo_run_8001.txt)）；
  运行 `scripts/trial_large.py` → `TRIAL RESULT: PASS`（33/33，
  [`trial_large_run_8001.txt`](trial_large_run_8001.txt)）。
* 对 :8000（工作树代码）运行 `scripts/demo_api.py` → `RESULT: PASS`
  （[`api_demo_run.txt`](api_demo_run.txt)）；`scripts/trial_large.py` →
  33/33 PASS（[`trial_large_run.txt`](trial_large_run.txt)）；
  jsdom 真实 `index.html`+`app.js` 冒烟 **26/26**
  （[`frontend_smoke_run.txt`](frontend_smoke_run.txt)，桥接到 :8000）。

在具备 Docker 的机器上，`docker compose up --build` 后访问
`http://localhost:8000` 即可得到与上述等价的运行结果。

### 5.3 64×64 大纸试折 / 盖印 / 跳退 / 再折（`trial_large.py` 实测摘要）

脚本对运行中的服务走真实 HTTP（urllib），33 项断言全过。操作链与关键输出：

1. `POST /api/session {64,64}` → 初始板 64×64、4096 格（建会话含双展开视图
   序列化约 122 ms）。
2. 十道等分减半折：
   `h k=32 top →64×32`、`v k=32 left →32×32`、`h k=16 →32×16`、
   `v k=16 →16×16`、`h k=8 →16×8`、`v k=8 →8×8`、`h k=4 →8×4`、
   `v k=4 →4×4`、`h k=2 →4×2`、`v k=2 →2×2`；每道响应深度集合依次为
   2/4/8/16/32/64/128/256/512/1024，最终 2×2 四格均 **1024 层**。
   HTTP 单折往返约 35–69 ms（主要是每次响应携带 8192 个 unfolded 单元的
   约 1–2 MB JSON；引擎本体在基准中为 0.019 ms）。
3. 在 (0,0) 盖 ↑：返回 `paper_cell={c:61,r:62}, face=B, material_dir=[0,-1],
   depth=1024`，栈顶符号 `(mx,my)=(-1,+1)`；新枚举接口返回 1024 层，
   末层（栈顶）与盖印目标完全一致，`[mx*0, my*-1]=[0,-1]` 与材料方向自洽。
4. 枚举 2×2 全部 4 个栈：层总数 4096，`(c,r)` 集合与 64×64 全部原纸格
   **排序后逐一相等、无重复**。
5. 历史跳退：按前端「退到此道前」语义 `undo steps=6`（跳到第 5 道折之前）
   → 板 **16×16**、`fold_count=4`、印记仍 1 枚、各格深度和 4096。
6. 退到中途**换折法**：改走不等分 `h k=3 side=bottom`（下侧 13 行上翻，
   新板高 `max(1,13)=13`，产生外伸）→ 板 **16×13**；payload 深度和 4096；
   逐格调用枚举接口遍历全部 **208 个栈**，枚举层总数仍为 4096、无错误。
7. 在换折后的 (0,0) 再盖 → `{c:48,r:63}, face=B, material_dir=[1,0], depth=16`，
   `mark_count=2`。
8. `undo steps=100` 全部跳退 → 恢复 **64×64**、`fold_count=0`；两枚印记保留，
   展开正面 0 枚 / 反面 2 枚箭头（与两次都盖在反面一致）。
9. 错误路径：`rows=65` → HTTP 400「纸格尺寸必须在 1～64 之间」；
   64×64 上 `fold h k=99` → 400「k 必须在 1～63 之间」；`GET /` HTML 含
   `max="64"` 与 `/static/js/app.js`。

4×4 经典剧本回归（`demo_api.py`）结果与改造前文档手算完全一致：
双折 2×2 每格 4 层；(0,0) 盖 ↑ 落在**原纸第 3 行第 2 列（c=1,r=2）B 面**、
材料方向 `[0,-1]`；两步退折后 4×4 平铺、印记保留；反面归正视图箭头朝上。
jsdom 冒烟覆盖的页面文案定位「原纸第 3 行第 2 列的反面」、×4 徽标、
退折按钮态、反面视图 `288×282` viewBox、一键演示自动切反面等 **26 项全过**。

---

## 6. 本次改动文件清单

| 文件 | 改动 |
| --- | --- |
| `paperproof/engine.py` | 核心重写为惰性栈表达式：新增 `Stack/LeafStack/ConcatStack/FlipStack`、`_resolve_index/_walk_layers/_compose_leaf`；`MAX_GRID=64`；折叠改节点构造+网格浅快照；新增 `enumerate_stack/iter_cell_layers/check_board`；`Layer/FoldRecord/Mark/PaperSession` 公共 API 与 payload 不变；模块文档更新 |
| `paperproof/engine_legacy.py` | **新增**：改造前物化引擎参考副本（MAX_GRID=64 + `work` 计数器），仅供基准/差分，不被 server/demo 导入 |
| `paperproof/server.py` | `/api/fold` 折后改调 `check_board()`；新增 `GET /api/stack/layers` 逐层枚举端点（含 sid 三种传递方式与 400 处理）；health 自动上报 64 |
| `paperproof/templates/index.html` | 注入 `window.PAPERPROOF_MAX_GRID`；新增 32×32、64×64 预设按钮（输入框 `max` 由模板渲染为 64） |
| `paperproof/static/js/app.js` | 使用 `PAPERPROOF_MAX_GRID` 替换两处硬编码 16；新增 `fitSvgCss` 自适应大网格宽度并在叠放/展开渲染时调用 |
| `paperproof/static/css/styles.css` | `.board-scroll` 改块级滚动、`#boardSvg` 加 `margin:0 auto`，保证超宽 SVG 可滚动且小图居中 |
| `tests/test_engine.py` | 尺寸上限用例更新为 64 合法 / 65 越界（其余 14 项不动） |
| `tests/test_lazy_engine.py` | **新增** 8 个惰性栈/零复制/64 大纸/新旧差分测试 |
| `tests/test_api.py` | **新增** 4 个 Flask API 测试（无 Flask 自动 skip） |
| `scripts/bench_fold.py` | **新增** 改造前后工作量与取层用时基准 + 差分核对 + JSON 输出 |
| `scripts/trial_large.py` | **新增** 64×64 大纸全流程 HTTP 试印脚本（33 项断言） |
| `README.md` | 更新上限、惰性模型说明、新端点/脚本/测试数、实测结论、Docker 限制与复现命令 |
| `docs/REFACTOR_REPORT_2026-12-03.md` | 本报告 |
| `docs/bench_fold_run.txt`、`docs/bench_fold_results.json`、`docs/test_run.txt`、`docs/selftest_run.txt`、`docs/trial_large_run.txt`、`docs/trial_large_run_8001.txt`、`docs/api_demo_run.txt`、`docs/api_demo_run_8001.txt`、`docs/frontend_smoke_run.txt` | 本轮实测证据输出 |

`Dockerfile`、`docker-compose.yml`、`requirements.txt`、`demo.py`、
`scripts/demo_api.py`、`scripts/frontend_smoke.js`、`scripts/selftest.sh`
逻辑未改（selftest 经 discover 自动覆盖新测试文件）。

---

## 7. 已完成功能（对照题面的交付状态）

1. ✅ 纸格上限 16→64（引擎校验、Flask health/页面输入 max、前端校验/钳制、预设按钮全链路）。
2. ✅ 折叠引擎惰性化：折叠与随折校验不遍历/复制厚栈整层；折叠路径 Layer 构造为 0（有测试与基准计数）。
3. ✅ 栈顶 O(表达式脊) 取用、按层号取单层不展开整栈；`stack[-1]/[i]/迭代/解包` 协议兼容。
4. ✅ 保留并强化自底向上枚举：引擎生成器/列表 API + 新 HTTP 端点，输出每层
   `index/c/r/face/mx/my/material_to_board`。
5. ✅ 不等长折搭接/外伸、逐道退折、历史跳退（按步数）、退中途换折法——几何不变，
   并有新旧引擎大规模差分 + HTTP 208 栈枚举兜底。
6. ✅ 盖印永久留在原纸面 `(c,r,face)`；叠放视图只显栈顶印记、展开正/反视图规则与
   反向归正 `(-dx,dy)` 全部不变；HTTP API 向后兼容（仅新增端点）。
7. ✅ 同板尺寸（2×2）不同厚度（16/64/256/1024）纸样的改造前后工作量与取层用时
   对比脚本与数据。
8. ✅ 试印页以容器同款 gunicorn 命令（含干净 `paperproof/` 副本）启动；完成
   64×64 试折十道、厚栈盖印、枚举核对、跳退 6 道、中途换不等分折、再盖印、全退。
9. ✅ 关键自测：27 项 unittest（23 纯引擎 + 4 API）、60+40 组随机差分、
   jsdom 26 项、两个 HTTP 脚本全 PASS；证据日志入库 `docs/`。
10. ✅ README 与本报告写明功能、实测结果与未完成项。

## 8. 未完成项 / 限制（如实列出）

1. **未在本沙箱真正执行 `docker compose up --build`**：环境无容器运行时、
   无 socket、非 root 且用户命名空间被禁；Compose/Dockerfile 仅做静态核对，
   运行验证用与 `CMD` 等价的 gunicorn + 干净包副本完成（命令、依赖版本、
   端口、健康检查路径一致，风险低）。在有 Docker 的环境应可直接复现；
   独立 Compose 二进制的 `compose config` 真解析因 GitHub 下载超时未做成。
2. 本轮**未重跑真实 Chromium/Playwright 截图**（沙箱无浏览器、无 root 装系统库）；
   前端由 jsdom 加载真实模板与 app.js 的 26 项冒烟覆盖交互与渲染结构，
   上一轮 `docs/shot-*`/`docs/snapshot-*` 截图对应的 4×4 几何与渲染规则本轮
   有测试与冒烟佐证未变；64×64 的真实像素观感（自适应滚动宽度）未做浏览器目检。
3. 每次 fold/stamp 响应仍携带完整 `unfolded` 双视图（64×64 时约 8192 单元、
   1–2 MB JSON，HTTP 往返 35–120 ms）——这是原有 API 契约与前端展开视图所需，
   本次为保持兼容未改为按需端点；引擎折叠本身已是 0.02 ms 级。
4. 取单层采用表达式脊即时合成（µs 级），未对栈顶/栈底加记忆化缓存；当前
   payload/盖印每格每次至多取一次栈顶，无实际瓶颈。
5. 既有产品边界不变：会话仅进程内存（Compose 固定 1 worker）、八方向符号箭头、
   仅整行/整列整侧 180° 折（不支持斜折/局部折/非整数缝）。
6. `paperproof/engine_legacy.py` 作为基准参照随包发布（不被运行时导入）；
   若后续希望镜像更小或避免混淆，可在 Dockerfile 中删除或移到 `scripts/`
   （注意 `.dockerignore` 已排除 `scripts/`，移过去则基准脚本需改用仓库根的
   本地路径导入——当前放在包内正是为了容器外 `PYTHONPATH=/workspace` 直接差分）。

## 9. 一键复现

```bash
# 引擎与差分测试（纯标准库）
PYTHONPATH=/workspace python3 -m unittest discover -s tests -p 'test_*.py' -v
bash scripts/selftest.sh

# 基准对比（产出 docs/bench_fold_run.txt 与 docs/bench_fold_results.json）
PYTHONPATH=/workspace python3 scripts/bench_fold.py --json docs/bench_fold_results.json

# 启动试印页（有 Docker：docker compose up --build；无 Docker：
#   pip install -r requirements.txt 后）
PYTHONPATH=. python3 -m gunicorn --workers 1 --threads 8 --timeout 60 \
  --bind 0.0.0.0:8000 paperproof.server:app

# 另开终端：
python3 scripts/demo_api.py  http://127.0.0.1:8000
python3 scripts/trial_large.py http://127.0.0.1:8000
NODE_PATH=/path/to/jsdom/node_modules node scripts/frontend_smoke.js http://127.0.0.1:8000
# 浏览器打开 http://localhost:8000/?rows=64&cols=64 （或点 64×64 预设）
```
