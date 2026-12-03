/* 前端冒烟测试：用 jsdom 加载真实 index.html + app.js，
 * 对正在运行的 Flask 服务模拟「选缝 → 折叠 → 盖印 → 退折 → 切反面 → 一键演示」。
 *
 * 运行（需先 npm install jsdom，或指定 NODE_PATH）：
 *   NODE_PATH=/tmp/jsdomtest/node_modules node scripts/frontend_smoke.js
 * 可选环境变量 BASE_URL（默认 http://127.0.0.1:8000）。
 */
const fs = require("fs");
const path = require("path");
const { JSDOM } = require("jsdom");

const ROOT = path.resolve(__dirname, "..");
const BASE = process.env.BASE_URL || "http://127.0.0.1:8000";
const results = [];
function check(name, cond, extra) {
  results.push({ name, ok: !!cond, extra: extra || "" });
  console.log(`${cond ? "PASS" : "FAIL"}  ${name}${extra ? "  :: " + extra : ""}`);
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function waitFor(fn, timeout = 8000, label) {
  const t0 = Date.now();
  let lastErr;
  while (Date.now() - t0 < timeout) {
    try {
      const v = fn();
      if (v) return v;
    } catch (e) { lastErr = e; }
    await sleep(60);
  }
  throw new Error("waitFor timeout: " + (label || "") + (lastErr ? " / " + lastErr.message : ""));
}

(async () => {
  const html = fs.readFileSync(path.join(ROOT, "paperproof", "templates", "index.html"), "utf8");
  const appJs = fs.readFileSync(path.join(ROOT, "paperproof", "static", "js", "app.js"), "utf8");

  const dom = new JSDOM(html, {
    url: BASE + "/",
    runScripts: "outside-only",
    pretendToBeVisual: true,
  });
  const { window } = dom;
  // jsdom 不提供 fetch，桥接到 Node 22 全局 fetch（指向真实 Flask）
  window.fetch = (url, opts) => fetch(new URL(url, BASE).toString(), opts);
  window.confirm = () => true;

  const doc = window.document;
  const svg = doc.getElementById("boardSvg");

  // 执行真实前端脚本
  window.eval(appJs);

  // 1) 初始 4×4 渲染
  await waitFor(() => svg.getAttribute("viewBox") === "0 0 224 224", 8000, "initial render");
  check("初始 viewBox 为 4×4 格 (224x224)", svg.getAttribute("viewBox") === "0 0 224 224");
  check("初始 16 个格子热区", svg.querySelectorAll(".cell-hit").length === 16,
        String(svg.querySelectorAll(".cell-hit").length));
  check("初始 6 条格缝热区", svg.querySelectorAll(".seam-hit").length === 6,
        String(svg.querySelectorAll(".seam-hit").length));
  check("连接状态变 ok", doc.getElementById("connDot").dataset.state === "ok",
        doc.getElementById("connText").textContent);

  function click(el) {
    el.dispatchEvent(new window.MouseEvent("click", { bubbles: true, cancelable: true }));
  }
  function seam(axis, k) {
    return svg.querySelector(`[data-kind="seam"][data-axis="${axis}"][data-k="${k}"]`);
  }
  function cell(x, y) {
    return svg.querySelector(`[data-kind="cell"][data-x="${x}"][data-y="${y}"]`);
  }

  // 2) 选横缝 k=2 → 折叠上半向下
  click(seam("h", 2));
  await waitFor(() => !doc.getElementById("foldBar").hidden, 2000, "fold bar shown");
  check("选中横缝后出现翻侧选择条", !doc.getElementById("foldBar").hidden);
  check("横折 A 按钮对应 top 侧", doc.getElementById("foldChoiceA").dataset.side === "top");
  click(doc.getElementById("foldChoiceA"));
  await waitFor(() => svg.getAttribute("viewBox") === "0 0 224 112", 8000, "after h fold");
  check("横折后板为 4×2 (viewBox 224x112)", svg.getAttribute("viewBox") === "0 0 224 112");
  check("横折后格缝热区 4 条", svg.querySelectorAll(".seam-hit").length === 4,
        String(svg.querySelectorAll(".seam-hit").length));
  check("横折后出现 8 个 ×2 层数徽标", svg.querySelectorAll(".depth-badge").length === 8,
        String(svg.querySelectorAll(".depth-badge").length));
  check("横折后 8 个格角标为反面朝上", svg.querySelectorAll(".face-chip text")[0]
        .textContent === "反");

  // 3) 选竖缝 k=2 → 左半向右
  click(seam("v", 2));
  await waitFor(() => doc.getElementById("foldChoiceA").dataset.side === "left", 2000, "v choice");
  click(doc.getElementById("foldChoiceA"));
  await waitFor(() => svg.getAttribute("viewBox") === "0 0 112 112", 8000, "after v fold");
  check("竖折后板为 2×2 (viewBox 112x112)", svg.getAttribute("viewBox") === "0 0 112 112");
  check("双折后 4 个 ×4 层数徽标",
    Array.from(svg.querySelectorAll(".depth-badge text")).every((t) => t.textContent === "×4"),
    Array.from(svg.querySelectorAll(".depth-badge text")).map((t) => t.textContent).join(","));

  // 4) 默认方向 ↑，点击 (0,0) 盖印
  click(cell(0, 0));
  await waitFor(() => doc.getElementById("markCount").textContent === "1", 8000, "stamp");
  check("盖印后印记计数为 1", doc.getElementById("markCount").textContent === "1");
  check("叠放 SVG 中绘制了红色箭头", svg.querySelectorAll('path[fill="#d43d2a"]').length === 1);
  const logText = doc.getElementById("logList").textContent;
  check("操作记录写出盖印定位（原纸第 3 行第 2 列反面）",
        logText.includes("原纸第 3 行第 2 列的反面"), logText.split("\n").pop());

  // 5) 退折两步
  click(doc.getElementById("btnUndo"));
  await waitFor(() => svg.getAttribute("viewBox") === "0 0 224 112", 8000, "undo 1");
  check("退第一道（竖折）后回到 4×2", svg.getAttribute("viewBox") === "0 0 224 112");
  click(doc.getElementById("btnUndo"));
  await waitFor(() => svg.getAttribute("viewBox") === "0 0 224 224", 8000, "undo 2");
  check("退第二道（横折）后回到 4×4", svg.getAttribute("viewBox") === "0 0 224 224");
  check("退折后印记仍在（计数 1）", doc.getElementById("markCount").textContent === "1");
  check("退折后撤销按钮禁用", doc.getElementById("btnUndo").disabled === true);

  // 6) 切到展开反面视图
  click(doc.querySelector('.tab[data-view="back"]'));
  await waitFor(() => svg.getAttribute("viewBox") !== "0 0 224 224", 2000, "back view");
  check("反面视图 viewBox 含坐标留白 (288x282)",
        svg.getAttribute("viewBox") === "0 0 288 282", svg.getAttribute("viewBox"));
  check("反面视图仍绘制该箭头", svg.querySelectorAll('path[fill="#d43d2a"]').length === 1);
  check("反面说明包含『原纸上边仍朝上』",
        doc.getElementById("viewCaption").textContent.includes("原纸上边仍朝上"));
  click(doc.querySelector('.tab[data-view="front"]'));
  await sleep(150);
  check("正面视图无该反面箭头", svg.querySelectorAll('path[fill="#d43d2a"]').length === 0);

  // 7) 一键演示按钮（真实异步序列 + 自动切反面）
  click(doc.getElementById("btnDemo"));
  await waitFor(() => doc.getElementById("logList").textContent.includes("核对结果"), 15000, "demo done");
  check("一键演示跑完并输出核对结果",
        doc.getElementById("logList").textContent.includes("箭头留在 原纸第 3 行、第 2 列的反面"));
  await waitFor(() => doc.querySelector('.tab[data-view="back"]').classList.contains("is-active"),
                3000, "demo switches to back");
  check("演示结束自动停在反面视图",
        doc.querySelector('.tab[data-view="back"]').classList.contains("is-active"));
  check("演示结束后反面视图有箭头", svg.querySelectorAll('path[fill="#d43d2a"]').length >= 1);

  const failed = results.filter((r) => !r.ok);
  console.log(`\n前端冒烟：${results.length - failed.length}/${results.length} 通过`);
  dom.window.close();
  process.exit(failed.length ? 1 : 0);
})().catch((e) => { console.error("SMOKE HARNESS ERROR:", e); process.exit(2); });
