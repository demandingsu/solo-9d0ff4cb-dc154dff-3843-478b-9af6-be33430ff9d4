/* 从真实 app.js 的渲染结果导出 SVG 快照，供人工/图像核对。
 * 运行：NODE_PATH=/tmp/jsdomtest/node_modules node scripts/snapshot_svg.js
 * 产物：docs/snapshot-*.svg
 */
const fs = require("fs");
const path = require("path");
const { JSDOM } = require("jsdom");

const ROOT = path.resolve(__dirname, "..");
const BASE = process.env.BASE_URL || "http://127.0.0.1:8000";
const OUT = path.join(ROOT, "docs");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function waitFor(fn, timeout = 8000) {
  const t0 = Date.now();
  while (Date.now() - t0 < timeout) { try { if (fn()) return; } catch (_) {} await sleep(60); }
  throw new Error("waitFor timeout");
}

(async () => {
  const html = fs.readFileSync(path.join(ROOT, "paperproof", "templates", "index.html"), "utf8");
  const appJs = fs.readFileSync(path.join(ROOT, "paperproof", "static", "js", "app.js"), "utf8");
  const dom = new JSDOM(html, { url: BASE + "/", runScripts: "outside-only", pretendToBeVisual: true });
  const { window } = dom;
  window.fetch = (url, opts) => fetch(new URL(url, BASE).toString(), opts);
  const doc = window.document;
  const svg = doc.getElementById("boardSvg");
  window.eval(appJs);

  const save = (name) => {
    const clone = svg.cloneNode(true);
    clone.setAttribute("xmlns", "http://www.w3.org/2000/svg");
    clone.setAttribute("width", "900");
    clone.setAttribute("height", "900");
    const style = `<style>text{font-family:"Noto Sans CJK SC","WenQuanYi Zen Hei","Microsoft YaHei",sans-serif;}</style>`;
    const out = `<?xml version="1.0" encoding="UTF-8"?>\n<svg xmlns="http://www.w3.org/2000/svg" viewBox="${svg.getAttribute("viewBox")}" width="900" height="900">${style}${clone.innerHTML}</svg>`;
    fs.writeFileSync(path.join(OUT, name), out);
    console.log("wrote", name, out.length, "bytes");
  };
  const click = (el) => el.dispatchEvent(new window.MouseEvent("click", { bubbles: true }));
  const seam = (a, k) => svg.querySelector(`[data-kind="seam"][data-axis="${a}"][data-k="${k}"]`);
  const cell = (x, y) => svg.querySelector(`[data-kind="cell"][data-x="${x}"][data-y="${y}"]`);

  await waitFor(() => svg.querySelectorAll(".cell-hit").length === 16);
  save("snapshot-1-initial-4x4.svg");

  click(seam("h", 2));
  await waitFor(() => !doc.getElementById("foldBar").hidden);
  click(doc.getElementById("foldChoiceA"));
  await waitFor(() => svg.getAttribute("viewBox") === "0 0 224 112");
  save("snapshot-2-after-hfold-4x2.svg");

  click(seam("v", 2));
  await waitFor(() => doc.getElementById("foldChoiceA").dataset.side === "left");
  click(doc.getElementById("foldChoiceA"));
  await waitFor(() => svg.getAttribute("viewBox") === "0 0 112 112");
  click(cell(0, 0));
  await waitFor(() => doc.getElementById("markCount").textContent === "1");
  await sleep(200);
  save("snapshot-3-double-fold-stamped-2x2.svg");

  click(doc.getElementById("btnUndo"));
  await waitFor(() => svg.getAttribute("viewBox") === "0 0 224 112");
  click(doc.getElementById("btnUndo"));
  await waitFor(() => svg.getAttribute("viewBox") === "0 0 224 224");
  click(doc.querySelector('.tab[data-view="back"]'));
  await waitFor(() => svg.getAttribute("viewBox") === "0 0 288 282");
  await sleep(150);
  save("snapshot-4-unfolded-back.svg");

  click(doc.querySelector('.tab[data-view="front"]'));
  await sleep(150);
  save("snapshot-5-unfolded-front.svg");

  dom.window.close();
})().catch((e) => { console.error(e); process.exit(1); });
