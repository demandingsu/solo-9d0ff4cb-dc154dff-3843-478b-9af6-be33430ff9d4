/* 包装方向标试印页 —— 原生 JS + SVG，所有翻折/盖印几何由 Flask 引擎计算。 */
(function () {
  "use strict";

  var CELL = 56;          // SVG 中每格的设计单位
  var PAD = 34;           // 展开视图四周坐标留白
  var ARROW_PATH =
    "M0,-20 L11,-3.5 L4,-3.5 L4,15 L-4,15 L-4,-3.5 L-11,-3.5 Z";
  var DIR_NAMES = {
    "0,-1": "上", "1,-1": "右上", "1,0": "右", "1,1": "右下",
    "0,1": "下", "-1,1": "左下", "-1,0": "左", "-1,-1": "左上"
  };

  var S = null;           // 服务端 state payload
  var sid = null;
  var ui = { view: "stack", dir: [0, -1], seam: null, busy: false };
  var toastTimer = null;
  // 纸格上限由服务端模板注入（试印页已放宽到 64×64），缺省回退 64。
  var MAX_GRID = Number(window.PAPERPROOF_MAX_GRID) || 64;

  var svg = document.getElementById("boardSvg");
  var stageMeta = document.getElementById("stageMeta");
  var viewCaption = document.getElementById("viewCaption");
  var foldBar = document.getElementById("foldBar");
  var foldSeamTitle = document.getElementById("foldSeamTitle");
  var foldSeamDesc = document.getElementById("foldSeamDesc");
  var foldChoiceA = document.getElementById("foldChoiceA");
  var foldChoiceB = document.getElementById("foldChoiceB");
  var hoverReadout = document.getElementById("hoverReadout");
  var historyList = document.getElementById("historyList");
  var logList = document.getElementById("logList");
  var markCount = document.getElementById("markCount");
  var btnUndo = document.getElementById("btnUndo");
  var btnUnfoldAll = document.getElementById("btnUnfoldAll");
  var btnDemo = document.getElementById("btnDemo");
  var toastEl = document.getElementById("toast");
  var connDot = document.getElementById("connDot");
  var connText = document.getElementById("connText");

  // ------------------------------------------------------------- HTTP
  function api(path, body) {
    return fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {})
    }).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (data) {
        if (!res.ok || data.ok === false) {
          throw new Error(data.error || ("请求失败（HTTP " + res.status + "）"));
        }
        return data;
      });
    });
  }

  function setConn(state, text) {
    connDot.dataset.state = state;
    connText.textContent = text;
  }

  function showToast(msg, isError) {
    toastEl.textContent = msg;
    toastEl.classList.toggle("toast-error", !!isError);
    toastEl.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { toastEl.hidden = true; }, 2800);
  }

  function addLog(text, kind) {
    var empty = logList.querySelector(".log-empty");
    if (empty) empty.remove();
    var li = document.createElement("li");
    li.className = "log-" + (kind || "");
    li.textContent = text;
    logList.appendChild(li);
    while (logList.children.length > 80) logList.removeChild(logList.firstChild);
    logList.scrollTop = logList.scrollHeight;
  }

  function setBusy(b) {
    ui.busy = b;
    document.body.classList.toggle("is-busy", b);
    btnDemo.disabled = b;
    // render() 常在 busy=true 期间刷新按钮态，这里在忙碌结束后立即纠正，
    // 避免退折按钮残留 disabled 属性（真实浏览器会拒绝点击禁用按钮）。
    if (S) {
      btnUndo.disabled = !S.can_undo || b;
      btnUnfoldAll.disabled = !S.can_undo || b;
    }
  }

  function wait(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }

  // ------------------------------------------------------------- SVG helpers
  function esc(s) {
    return String(s).replace(/[&<>"']/g, function (ch) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch];
    });
  }

  function arrowSVG(arrows, cx, cy, unit) {
    if (!arrows || !arrows.length) return "";
    var n = arrows.length;
    return arrows.map(function (a, i) {
      var ox = 0, oy = 0, shrink = 1;
      if (n > 1) {
        var ang = (i / n) * Math.PI * 2 - Math.PI / 2;
        var rad = unit * 0.19;
        ox = Math.cos(ang) * rad;
        oy = Math.sin(ang) * rad;
        shrink = 0.6;
      }
      var theta = Math.atan2(a.dir[0], -a.dir[1]) * 180 / Math.PI;
      var sc = (unit / CELL) * shrink;
      return '<g transform="translate(' + (cx + ox).toFixed(2) + " " + (cy + oy).toFixed(2) +
        ") rotate(" + theta.toFixed(2) + ") scale(" + sc.toFixed(3) + ')">' +
        '<path d="' + ARROW_PATH + '" fill="#d43d2a" stroke="#8f1d10" stroke-width="1.4" ' +
        'stroke-linejoin="round"/></g>';
    }).join("");
  }

  function faceChip(x, y, face, unit) {
    var w = unit * 0.36, h = unit * 0.29;
    var fx = x + unit * 0.07, fy = y + unit * 0.07;
    var bg = face === "F" ? "#f1e2b8" : "#cfdff6";
    var fg = face === "F" ? "#7c5a10" : "#23508f";
    return '<g class="face-chip">' +
      '<rect x="' + fx.toFixed(1) + '" y="' + fy.toFixed(1) + '" width="' + w.toFixed(1) +
      '" height="' + h.toFixed(1) + '" rx="4" fill="' + bg + '" stroke="' + fg +
      '" stroke-opacity="0.55" stroke-width="1"/>' +
      '<text x="' + (fx + w / 2).toFixed(1) + '" y="' + (fy + h / 2 + 0.5).toFixed(1) +
      '" font-size="' + (unit * 0.2).toFixed(1) + '" font-weight="700" text-anchor="middle" ' +
      'dominant-baseline="central" fill="' + fg + '">' + (face === "F" ? "正" : "反") + "</text></g>";
  }

  function depthBadge(x, y, depth, unit) {
    if (depth <= 1) return "";
    var cx = x + unit - unit * 0.16, cy = y + unit * 0.16, r = unit * 0.17;
    return '<g class="depth-badge">' +
      '<circle cx="' + cx.toFixed(1) + '" cy="' + cy.toFixed(1) + '" r="' + r.toFixed(1) +
      '" fill="#33415c" stroke="#fff" stroke-width="1.4"/>' +
      '<text x="' + cx.toFixed(1) + '" y="' + (cy + 0.5).toFixed(1) + '" font-size="' +
      (unit * 0.19).toFixed(1) + '" font-weight="700" text-anchor="middle" dominant-baseline="central" ' +
      'fill="#ffffff">×' + depth + "</text></g>";
  }

  // ------------------------------------------------------------- render: stack
  // 大纸（到 64×64）时按可读的屏幕格宽设定 CSS 宽度，超出卡片则横向滚动；
  // 只改 CSS 尺寸，不动 viewBox（坐标换算仍以 viewBox 格单位为准）。
  function fitSvgCss(cols) {
    var cssWidth = Math.max(720, cols * 20); // 小纸保持约 720px 大格；大纸每格≥20px
    svg.style.maxWidth = "none";
    svg.style.width = cssWidth + "px";
  }

  function renderStack() {
    var b = S.board, W = b.w, H = b.h;
    svg.setAttribute("viewBox", "0 0 " + W * CELL + " " + H * CELL);
    fitSvgCss(W);
    svg.classList.toggle("demo-busy", ui.busy);

    var html = [];
    // 1) 格面
    b.cells.forEach(function (cell) {
      var x = cell.x * CELL, y = cell.y * CELL;
      var fill = cell.top.face === "F" ? "#fffdf3" : "#e9f0fb";
      html.push('<rect x="' + x + '" y="' + y + '" width="' + CELL + '" height="' + CELL +
        '" fill="' + fill + '" stroke="#cbbf9e" stroke-width="1.2"/>');
    });
    // 外框
    html.push('<rect x="0.6" y="0.6" width="' + (W * CELL - 1.2) + '" height="' + (H * CELL - 1.2) +
      '" fill="none" stroke="#7a6a45" stroke-width="2.4"/>');

    // 2) 格缝虚线（ guides，位于内容之下；不接收事件）
    var seamSel = ui.seam;
    for (var k = 1; k < H; k++) {
      var y = k * CELL;
      var selH = seamSel && seamSel.axis === "h" && seamSel.k === k;
      html.push('<line id="seam-line-h-' + k + '" class="seam-line' + (selH ? " seam-selected seam-selected-glow" : "") +
        '" x1="0" y1="' + y + '" x2="' + W * CELL + '" y2="' + y +
        '" stroke="' + (selH ? "#c0392b" : "#b7791f") + '" stroke-width="' + (selH ? 5 : 2.6) +
        '" stroke-dasharray="11 7" pointer-events="none"/>');
    }
    for (var k2 = 1; k2 < W; k2++) {
      var x = k2 * CELL;
      var selV = seamSel && seamSel.axis === "v" && seamSel.k === k2;
      html.push('<line id="seam-line-v-' + k2 + '" class="seam-line' + (selV ? " seam-selected seam-selected-glow" : "") +
        '" x1="' + x + '" y1="0" x2="' + x + '" y2="' + H * CELL +
        '" stroke="' + (selV ? "#c0392b" : "#b7791f") + '" stroke-width="' + (selV ? 5 : 2.6) +
        '" stroke-dasharray="11 7" pointer-events="none"/>');
    }

    // 3) 内容：面别角标、层数徽标、箭头（压在格缝之上）
    b.cells.forEach(function (cell) {
      var cx = cell.x * CELL + CELL / 2, cy = cell.y * CELL + CELL / 2;
      html.push(faceChip(cell.x * CELL, cell.y * CELL, cell.top.face, CELL));
      html.push(depthBadge(cell.x * CELL, cell.y * CELL, cell.depth, CELL));
      html.push(arrowSVG(cell.arrows, cx, cy, CELL));
    });

    // 4) 格子点击层
    b.cells.forEach(function (cell) {
      html.push('<rect class="cell-hit" data-kind="cell" data-x="' + cell.x + '" data-y="' + cell.y +
        '" x="' + cell.x * CELL + '" y="' + cell.y * CELL + '" width="' + CELL + '" height="' + CELL +
        '" fill="transparent" pointer-events="all"/>');
    });

    // 5) 格缝热区（最上层，压住边界；实际动作由坐标换算裁决，交点不会误选）
    for (var kh = 1; kh < H; kh++) {
      html.push('<rect class="seam-hit" data-kind="seam" data-axis="h" data-k="' + kh +
        '" x="0" y="' + (kh * CELL - 9) + '" width="' + W * CELL + '" height="18" fill="transparent" pointer-events="all"/>');
    }
    for (var kv = 1; kv < W; kv++) {
      html.push('<rect class="seam-hit" data-kind="seam" data-axis="v" data-k="' + kv +
        '" x="' + (kv * CELL - 9) + '" y="0" width="18" height="' + H * CELL + '" fill="transparent" pointer-events="all"/>');
    }

    svg.innerHTML = html.join("");

    var totalLayers = b.cells.reduce(function (n, c) { return n + c.depth; }, 0);
    var maxDepth = b.cells.reduce(function (m, c) { return Math.max(m, c.depth); }, 1);
    stageMeta.innerHTML = "叠放板 <b>" + W + "×" + H + "</b> 格 · 纸层总数 " + totalLayers +
      " · 最多 <b>" + maxDepth + "</b> 层 · 已折 <b>" + S.fold_count + "</b> 道";
    viewCaption.innerHTML = "操作方式：点击<b>琥珀色虚线格缝</b>选缝并选择翻侧；选定箭头方向后点击任意格盖印。" +
      "当前画面就是折叠后的叠放视角，<b>只显示每格最上层朝上一面</b>的印记。";
  }

  // ------------------------------------------------------------- render: unfolded
  function renderUnfolded(view) {
    var data = S.unfolded[view];
    var R = data.rows, C = data.cols;
    var ox = PAD + 18, oy = PAD + 12; // 网格原点（给坐标数字留位）
    var vw = ox + C * CELL + 12;
    var vh = oy + R * CELL + 12;
    svg.setAttribute("viewBox", "0 0 " + vw + " " + vh);
    fitSvgCss(C);
    svg.classList.remove("demo-busy");

    var fill = view === "front" ? "#fffdf3" : "#e9f0fb";
    var chipFace = view === "front" ? "F" : "B";
    var html = [];

    // 坐标表头
    for (var c = 0; c < C; c++) {
      html.push('<text x="' + (ox + c * CELL + CELL / 2) + '" y="20" font-size="12" text-anchor="middle" ' +
        'fill="#8d7c56" font-weight="700">' + (c + 1) + "</text>");
    }
    for (var r = 0; r < R; r++) {
      html.push('<text x="16" y="' + (oy + r * CELL + CELL / 2) + '" font-size="12" text-anchor="middle" ' +
        'dominant-baseline="central" fill="#8d7c56" font-weight="700">' + (r + 1) + "</text>");
    }
    // 原纸上边标记
    html.push('<text x="' + (ox + (C * CELL) / 2) + '" y="40" font-size="12.5" text-anchor="middle" ' +
      'fill="#96281b" font-weight="700">▲ 原纸上边（视图中朝上）</text>');

    data.cells.forEach(function (cell) {
      var x = ox + cell.c * CELL, y = oy + cell.r * CELL;
      html.push('<rect x="' + x + '" y="' + y + '" width="' + CELL + '" height="' + CELL +
        '" fill="' + fill + '" stroke="#cbbf9e" stroke-width="1.2"/>');
      html.push(arrowSVG(cell.arrows, x + CELL / 2, y + CELL / 2, CELL));
      html.push('<rect class="uf-cell-hit" data-kind="ufcell" data-c="' + cell.c + '" data-r="' + cell.r +
        '" x="' + x + '" y="' + y + '" width="' + CELL + '" height="' + CELL +
        '" fill="transparent" pointer-events="all"/>');
    });
    html.push('<rect x="' + (ox + 0.6) + '" y="' + (oy + 0.6) + '" width="' + (C * CELL - 1.2) +
      '" height="' + (R * CELL - 1.2) + '" fill="none" stroke="#7a6a45" stroke-width="2.4"/>');

    svg.innerHTML = html.join("");

    var arrowTotal = data.cells.reduce(function (n, c2) { return n + c2.arrows.length; }, 0);
    if (view === "front") {
      stageMeta.innerHTML = "展开 · <b>正面</b> " + R + "×" + C + " · 原纸上边朝上 · 正面印记 <b>" + arrowTotal + "</b> 枚";
      viewCaption.innerHTML = "这是把纸<b>完全展开后正面</b>的核对视图：原纸第 1 行一侧始终在画面上方，" +
        "箭头方向即它在原纸正面的方向。折痕状态不会被改变，切回『叠放操作视图』可继续折/盖。";
    } else {
      stageMeta.innerHTML = "展开 · <b>反面</b> " + R + "×" + C + " · 原纸上边朝上（左右已归正）· 反面印记 <b>" + arrowTotal + "</b> 枚";
      viewCaption.innerHTML = "这是把纸<b>完全展开后从反面看</b>的核对视图：已按要求让<b>原纸上边仍朝上</b>，" +
        "因此原纸左右与正面视图镜像；盖在被翻到上方的反面的箭头在这里定位与判向。";
    }
  }

  function render() {
    if (!S) return;
    markCount.textContent = S.mark_count;
    btnUndo.disabled = !S.can_undo || ui.busy;
    btnUnfoldAll.disabled = !S.can_undo || ui.busy;
    syncViewTabs();
    renderHistory();
    renderFoldBar();
    if (ui.view === "stack") renderStack();
    else renderUnfolded(ui.view);
  }

  function syncViewTabs() {
    var tabs = document.querySelectorAll(".tab");
    tabs.forEach(function (t) {
      var on = t.dataset.view === ui.view;
      t.classList.toggle("is-active", on);
      t.setAttribute("aria-selected", on ? "true" : "false");
    });
  }

  function renderHistory() {
    if (!S.history.length) {
      historyList.innerHTML = '<li class="empty">还没有折痕。点一条格缝开始试折。</li>';
      return;
    }
    var html = S.history.slice().reverse().map(function (h) {
      var steps = S.history.length - h.seq + 1;
      return '<li class="hist-item' + (h.seq === S.fold_count ? " latest" : "") + '">' +
        '<span class="hist-seq">' + h.seq + "</span>" +
        '<div class="hist-body"><div class="hist-label"></div>' +
        '<div class="hist-meta">折后板 ' + h.to[0] + "×" + h.to[1] + "（折前 " + h.from[0] + "×" + h.from[1] +
        "）· " + (h.axis === "h" ? "横向缝" : "竖向缝") + "</div></div>" +
        '<button class="hist-undo" type="button" data-steps="' + steps + '" title="退掉这一道及其后的所有折法">退到此道前</button>' +
        "</li>";
    }).join("");
    historyList.innerHTML = html;
    historyList.querySelectorAll(".hist-label").forEach(function (el, i) {
      el.textContent = S.history.slice().reverse()[i].label;
    });
  }

  function renderFoldBar() {
    if (!ui.seam || ui.view !== "stack" || !S) {
      foldBar.hidden = true;
      return;
    }
    var b = S.board;
    foldBar.hidden = false;
    if (ui.seam.axis === "h") {
      var k = ui.seam.k;
      foldSeamTitle.textContent = "已选中横向格缝：第 " + k + " 行与第 " + (k + 1) + " 行之间";
      foldSeamDesc.textContent = "沿这条水平缝把一侧 180° 翻面，叠到另一侧上方；被翻纸包的多层会倒序。";
      foldChoiceA.dataset.side = "top";
      foldChoiceA.textContent = "上侧 " + k + " 行 ↓ 向下叠";
      foldChoiceB.dataset.side = "bottom";
      foldChoiceB.textContent = "下侧 " + (b.h - k) + " 行 ↑ 向上叠";
    } else {
      var kv = ui.seam.k;
      foldSeamTitle.textContent = "已选中竖向格缝：第 " + kv + " 列与第 " + (kv + 1) + " 列之间";
      foldSeamDesc.textContent = "沿这条竖直缝把一侧 180° 翻面，叠到另一侧上方；被翻纸包的多层会倒序。";
      foldChoiceA.dataset.side = "left";
      foldChoiceA.textContent = "左侧 " + kv + " 列 → 向右叠";
      foldChoiceB.dataset.side = "right";
      foldChoiceB.textContent = "右侧 " + (b.w - kv) + " 列 ← 向左叠";
    }
  }

  function syncDirButtons() {
    var key = ui.dir[0] + "," + ui.dir[1];
    document.querySelectorAll(".dir-btn").forEach(function (btn) {
      btn.classList.toggle("is-active", btn.dataset.dir === key);
    });
  }

  // ------------------------------------------------------------- actions
  function newPaper(rows, cols) {
    setBusy(true);
    api("/api/session", { rows: rows, cols: cols }).then(function (d) {
      sid = d.sid; S = d.state; ui.seam = null; ui.view = "stack";
      document.getElementById("inpRows").value = rows;
      document.getElementById("inpCols").value = cols;
      setConn("ok", "Flask 已连接 · 会话 " + sid.slice(0, 8));
      addLog("新建纸张：" + rows + " 行 × " + cols + " 列，正面朝上。", "action");
      render();
      showToast("已新建 " + rows + "×" + cols + " 纸张");
    }).catch(function (err) {
      setConn("error", "连接失败");
      showToast(err.message, true);
      addLog("新建纸张失败：" + err.message, "error");
    }).then(function () { setBusy(false); });
  }

  function doFold(side) {
    if (!ui.seam || ui.busy) return;
    var seam = { axis: ui.seam.axis, k: ui.seam.k };
    setBusy(true);
    api("/api/fold", { sid: sid, axis: seam.axis, k: seam.k, side: side }).then(function (d) {
      S = d.state; ui.seam = null;
      addLog("第 " + d.fold.seq + " 道折：" + d.fold.label + " → 板 " + d.state.board.w + "×" + d.state.board.h, "action");
      render();
    }).catch(function (err) {
      showToast(err.message, true);
      addLog("折叠失败：" + err.message, "error");
    }).then(function () { setBusy(false); });
  }

  function doStamp(x, y) {
    if (ui.busy) return;
    var dir = ui.dir.slice();
    setBusy(true);
    api("/api/stamp", { sid: sid, x: x, y: y, dir: dir }).then(function (d) {
      S = d.state;
      var st = d.stamp;
      addLog("盖印叠放格 (" + (x + 1) + "," + (y + 1) + ")，方向 " + DIR_NAMES[dir.join(",")] +
        " → 只印最上层：原纸第 " + (st.paper_cell.r + 1) + " 行第 " + (st.paper_cell.c + 1) +
        " 列的" + (st.face === "F" ? "正面" : "反面") + "（该格共 " + st.depth + " 层）", "stamp");
      render();
    }).catch(function (err) {
      showToast(err.message, true);
      addLog("盖印失败：" + err.message, "error");
    }).then(function () { setBusy(false); });
  }

  function doUndo(steps) {
    if (ui.busy) return;
    setBusy(true);
    api("/api/undo", { sid: sid, steps: steps }).then(function (d) {
      S = d.state; ui.seam = null;
      addLog("退折 " + d.undone + " 道，当前剩余 " + S.fold_count + " 道折痕；印记仍留在原纸面。", "action");
      render();
    }).catch(function (err) {
      showToast(err.message, true);
    }).then(function () { setBusy(false); });
  }

  function clearMarks() {
    if (ui.busy) return;
    setBusy(true);
    api("/api/clear-marks", { sid: sid }).then(function (d) {
      S = d.state;
      addLog("已清空全部 " + d.removed + " 枚印记。", "action");
      render();
      showToast("已清空印记");
    }).catch(function (err) { showToast(err.message, true); })
      .then(function () { setBusy(false); });
  }

  // ------------------------------------------------------------- demo
  async function runDemo() {
    if (ui.busy) return;
    setBusy(true);
    try {
      addLog("── 一键演示开始：4×4 多层纸盖印 + 逐步展开 ──", "demo");
      var d = await api("/api/session", { rows: 4, cols: 4 });
      sid = d.sid; S = d.state;
      ui.view = "stack"; ui.seam = null; ui.dir = [0, -1]; syncDirButtons();
      document.getElementById("inpRows").value = 4;
      document.getElementById("inpCols").value = 4;
      setConn("ok", "Flask 已连接 · 演示会话 " + sid.slice(0, 8));
      render();
      await wait(700);

      d = await api("/api/fold", { sid: sid, axis: "h", k: 2, side: "top" });
      S = d.state; render();
      addLog("演示 1/5：横缝 k=2，上半 2 行向下翻 → 板 2×4，每格 2 层，被翻层变反面朝上且栈序倒序。", "demo");
      await wait(1000);

      d = await api("/api/fold", { sid: sid, axis: "v", k: 2, side: "left" });
      S = d.state; render();
      addLog("演示 2/5：竖缝 k=2，左侧 2 列（含多层纸包）向右翻 → 板 2×2，每格 4 层。", "demo");
      await wait(1000);

      d = await api("/api/stamp", { sid: sid, x: 0, y: 0, dir: [0, -1] });
      S = d.state; render();
      var st = d.stamp;
      addLog("演示 3/5：在左上角叠放格盖 ↑ 箭头；最上层是原纸第 " + (st.paper_cell.r + 1) +
        " 行第 " + (st.paper_cell.c + 1) + " 列的" + (st.face === "F" ? "正面" : "反面") +
        "，箭头材料方向 " + DIR_NAMES[st.material_dir.join(",")] + "。", "stamp");
      showToast("已在 4 层叠放的最上层盖印");
      await wait(1200);

      d = await api("/api/undo", { sid: sid, steps: 1 });
      S = d.state; render();
      addLog("演示 4/5：退掉竖折，回到横折后的 2×4；箭头随原纸层回到该状态，未被擦除。", "demo");
      await wait(1000);

      d = await api("/api/undo", { sid: sid, steps: 1 });
      S = d.state; render();
      addLog("演示 5/5：再退横折，4×4 完全展开、正面朝上。", "demo");
      await wait(900);

      ui.view = "back";
      render();
      var bc = S.unfolded.back.cells.filter(function (c) {
        return c.c === st.paper_cell.c && c.r === st.paper_cell.r;
      })[0];
      var fc = S.unfolded.front.cells.filter(function (c) {
        return c.c === st.paper_cell.c && c.r === st.paper_cell.r;
      })[0];
      var where = "原纸第 " + (st.paper_cell.r + 1) + " 行、第 " + (st.paper_cell.c + 1) + " 列的" +
        (st.face === "F" ? "正面" : "反面");
      var orient = "";
      if (st.face === "B" && bc && bc.arrows.length) {
        orient = "；反面归正视图中箭头朝" + DIR_NAMES[bc.arrows[bc.arrows.length - 1].dir.join(",")];
      } else if (st.face === "F" && fc && fc.arrows.length) {
        orient = "；正面视图中箭头朝" + DIR_NAMES[fc.arrows[fc.arrows.length - 1].dir.join(",")];
      }
      addLog("核对结果：箭头留在 " + where + orient + "。可切换『展开 · 正面 / 反面』继续查看。", "demo");
      showToast("演示完成：印记位置与朝向已在展开视图中核对");
    } catch (err) {
      showToast("演示中断：" + err.message, true);
      addLog("演示中断：" + err.message, "error");
    } finally {
      setBusy(false);
    }
  }

  // ------------------------------------------------------------- events
  document.querySelectorAll(".tab").forEach(function (t) {
    t.addEventListener("click", function () {
      ui.view = t.dataset.view;
      hoverReadout.textContent = "把鼠标移到格子上可查看位置与层数信息。";
      render();
    });
  });

  document.querySelectorAll(".dir-btn").forEach(function (btn) {
    btn.addEventListener("click", function () {
      ui.dir = btn.dataset.dir.split(",").map(Number);
      syncDirButtons();
    });
  });

  document.querySelectorAll(".preset").forEach(function (btn) {
    btn.addEventListener("click", function () {
      document.getElementById("inpRows").value = btn.dataset.rows;
      document.getElementById("inpCols").value = btn.dataset.cols;
      newPaper(Number(btn.dataset.rows), Number(btn.dataset.cols));
    });
  });

  document.getElementById("btnNew").addEventListener("click", function () {
    var rows = parseInt(document.getElementById("inpRows").value, 10);
    var cols = parseInt(document.getElementById("inpCols").value, 10);
    if (!Number.isInteger(rows) || !Number.isInteger(cols) ||
        rows < 1 || rows > MAX_GRID || cols < 1 || cols > MAX_GRID) {
      showToast("行数和列数必须是 1～" + MAX_GRID + " 的整数", true);
      return;
    }
    newPaper(rows, cols);
  });

  btnUndo.addEventListener("click", function () { doUndo(1); });
  btnUnfoldAll.addEventListener("click", function () {
    if (S) doUndo(S.history.length);
  });
  document.getElementById("btnClearMarks").addEventListener("click", clearMarks);
  btnDemo.addEventListener("click", runDemo);
  document.getElementById("foldCancel").addEventListener("click", function () {
    ui.seam = null; render();
  });
  foldChoiceA.addEventListener("click", function () { doFold(foldChoiceA.dataset.side); });
  foldChoiceB.addEventListener("click", function () { doFold(foldChoiceB.dataset.side); });

  historyList.addEventListener("click", function (e) {
    var btn = e.target.closest ? e.target.closest(".hist-undo") : null;
    if (btn) doUndo(Number(btn.dataset.steps));
  });

  // SVG 事件委托：选缝 / 盖印 / 悬停读数
  // 把鼠标事件坐标换算到 SVG viewBox（格单位）。优先用 getScreenCTM，
  // 再用 getBoundingClientRect + viewBox 比例兜底（jsdom 等无布局环境）。
  function eventToBoard(e) {
    try {
      if (svg.getScreenCTM) {
        var pt = svg.createSVGPoint ? svg.createSVGPoint() : { x: e.clientX, y: e.clientY };
        if (svg.createSVGPoint) { pt.x = e.clientX; pt.y = e.clientY; }
        var ctm = svg.getScreenCTM();
        if (ctm) {
          var p = pt.matrixTransform(ctm.inverse());
          if (isFinite(p.x) && isFinite(p.y)) return { x: p.x, y: p.y };
        }
      }
    } catch (_) { /* 落到 rect 换算 */ }
    var rect = svg.getBoundingClientRect ? svg.getBoundingClientRect() : { left: 0, top: 0, width: 0, height: 0 };
    var vb = svg.viewBox && svg.viewBox.baseVal;
    if (!vb || !rect.width || !rect.height) return null;
    var scale = Math.min(rect.width / vb.width, rect.height / vb.height);
    if (!isFinite(scale) || scale === 0) return null;
    var ox = rect.left + (rect.width - vb.width * scale) / 2;
    var oy = rect.top + (rect.height - vb.height * scale) / 2;
    return { x: (e.clientX - ox) / scale + vb.x, y: (e.clientY - oy) / scale + vb.y };
  }

  var SEAM_TOL = 9; // 格单位容差（CELL=56，约半格的 1/6）
  function pickSeam(p) {
    var W = S.board.w, H = S.board.h, best = null;
    function consider(axis, k, d) {
      if (d <= SEAM_TOL && (!best || d < best.d)) best = { axis: axis, k: k, d: d };
    }
    for (var k = 1; k < H; k++) consider("h", k, Math.abs(p.y - k * CELL));
    for (var kv = 1; kv < W; kv++) consider("v", kv, Math.abs(p.x - kv * CELL));
    return best;
  }

  function selectSeam(seam) {
    ui.seam = { axis: seam.axis, k: seam.k };
    render();
    addLog("选中" + (seam.axis === "h" ? "横" : "竖") + "格缝第 " + seam.k + " 道，请选择翻侧。", "");
  }

  svg.addEventListener("click", function (e) {
    if (ui.view !== "stack" || !S || ui.busy) return;
    var p = eventToBoard(e);
    if (p && isFinite(p.x) && isFinite(p.y)) {
      var seam = pickSeam(p);
      if (seam) { selectSeam(seam); return; }
      var cx = Math.floor(p.x / CELL), cy = Math.floor(p.y / CELL);
      if (cx >= 0 && cx < S.board.w && cy >= 0 && cy < S.board.h) {
        doStamp(cx, cy);
        return;
      }
    }
    // 无布局环境（如 jsdom 直接在热区元素上派发事件）：退回事件目标委托
    var el = e.target.closest ? e.target.closest("[data-kind]") : null;
    if (!el) return;
    if (el.dataset.kind === "seam") {
      selectSeam({ axis: el.dataset.axis, k: Number(el.dataset.k) });
    } else if (el.dataset.kind === "cell") {
      doStamp(Number(el.dataset.x), Number(el.dataset.y));
    }
  });

  svg.addEventListener("pointerover", function (e) {
    var el = e.target.closest ? e.target.closest("[data-kind]") : null;
    if (!el) return;
    if (el.dataset.kind === "seam") {
      var line = document.getElementById("seam-line-" + el.dataset.axis + "-" + el.dataset.k);
      if (line) line.classList.add("seam-hover");
    } else if (el.dataset.kind === "cell" && S) {
      var x = Number(el.dataset.x), y = Number(el.dataset.y);
      var cell = S.board.cells.filter(function (c) { return c.x === x && c.y === y; })[0];
      if (cell) {
        hoverReadout.textContent = "叠放格 (" + (x + 1) + "," + (y + 1) + ")：" + cell.depth +
          " 层；最上层 = 原纸第 " + (cell.top.r + 1) + " 行第 " + (cell.top.c + 1) + " 列 · " +
          (cell.top.face === "F" ? "正面朝上" : "反面朝上") + "；可见箭头 " + cell.arrows.length + " 枚。";
      }
    } else if (el.dataset.kind === "ufcell" && S) {
      var c = Number(el.dataset.c), r = Number(el.dataset.r);
      var view = ui.view;
      var data = S.unfolded[view];
      var uc = data.cells.filter(function (cc) { return cc.c === c && cc.r === r; })[0];
      hoverReadout.textContent = "展开" + (view === "front" ? "正面" : "反面") + "格（第 " + (r + 1) +
        " 行、第 " + (c + 1) + " 列）：印记 " + (uc ? uc.arrows.length : 0) + " 枚。";
    }
  });

  svg.addEventListener("pointerout", function (e) {
    var el = e.target.closest ? e.target.closest("[data-kind]") : null;
    if (!el) return;
    if (el.dataset.kind === "seam") {
      var line = document.getElementById("seam-line-" + el.dataset.axis + "-" + el.dataset.k);
      if (line) line.classList.remove("seam-hover");
    }
  });

  // ------------------------------------------------------------- boot
  function boot() {
    var params = new URLSearchParams(location.search);
    var rows = parseInt(params.get("rows") || "4", 10);
    var cols = parseInt(params.get("cols") || "4", 10);
    if (!(rows >= 1 && rows <= MAX_GRID)) rows = 4;
    if (!(cols >= 1 && cols <= MAX_GRID)) cols = 4;
    document.getElementById("inpRows").value = rows;
    document.getElementById("inpCols").value = cols;
    setConn("loading", "正在连接 Flask…");
    api("/api/session", { rows: rows, cols: cols }).then(function (d) {
      sid = d.sid; S = d.state;
      setConn("ok", "Flask 已连接 · 会话 " + sid.slice(0, 8));
      addLog("试印页就绪：" + rows + "×" + cols + " 纸张已加载（会话 " + sid.slice(0, 8) + "）。", "ok");
      render();
      if (params.get("demo") === "1") {
        setTimeout(runDemo, 500);
      }
    }).catch(function (err) {
      setConn("error", "Flask 未连接");
      stageMeta.textContent = "后端连接失败";
      viewCaption.textContent = "请先用 docker compose up --build 或 python -m paperproof.server 启动 Flask。";
      showToast("无法连接 Flask：" + err.message, true);
    });
  }

  boot();
})();
