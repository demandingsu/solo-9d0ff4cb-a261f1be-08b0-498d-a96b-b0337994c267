"use strict";

let MAX_OPEN_LINES = 12;

const $ = (sel) => document.querySelector(sel);
const esc = (value) =>
  String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));

// state 始终是“服务端认可并生效”的接法；耳机必听/禁听输入框里未提交的
// 内容是草稿，不写进 state，回复到达时也不被盖掉（见 adoptServerState）。
let state = null;   // {lines:[{id,source,targets,locked,closed}], headphones:[{id,must,forbid}]}
let busy = false;        // 线路类请求（计算/试关/恢复）在途
let saveRunning = false; // 名单保存队列正在逐笔提交
const saveQueue = [];    // 待提交的名单改动，按点击先后排队

/* ------------------------------------------------------------------ model */

function openLines() {
  return state.lines.filter((ln) => !ln.closed);
}

function nextId(prefix, used) {
  let n = 1;
  while (used.has(`${prefix}${n}`)) n += 1;
  return `${prefix}${n}`;
}

function bodyFor(extra) {
  return {
    lines: state.lines.map((ln) => ({
      id: ln.id,
      source: ln.source,
      targets: [...ln.targets],
      locked: !!ln.locked,
      closed: !!ln.closed,
    })),
    headphones: state.headphones.map((hp) => ({
      id: hp.id,
      must: [...hp.must],
      forbid: [...hp.forbid],
    })),
    ...extra,
  };
}

async function loadMeta() {
  try {
    const res = await fetch("/api/meta");
    const meta = await res.json();
    if (Number.isInteger(meta.max_lines) && meta.max_lines > 0) {
      MAX_OPEN_LINES = meta.max_lines;
      $("#meta").textContent = `最多 ${MAX_OPEN_LINES} 条送声线路`;
    }
  } catch {
    /* keep the default cap */
  }
}

function parseNames(text) {
  return String(text ?? "").split(/[,，、]/).map((s) => s.trim()).filter(Boolean);
}

function sameNames(a, b) {
  return a.length === b.length && a.every((x, i) => x === b[i]);
}

function sameLines(a, b) {
  return a.length === b.length && a.every((ln, i) => {
    const other = b[i];
    return ln.id === other.id && ln.source === other.source
      && ln.locked === other.locked && ln.closed === other.closed
      && JSON.stringify(ln.targets) === JSON.stringify(other.targets);
  });
}

function normalizeState(draft) {
  return {
    lines: draft.lines.map((ln) => ({
      id: ln.id, source: ln.source, targets: [...ln.targets],
      locked: !!ln.locked, closed: !!ln.closed,
    })),
    headphones: draft.headphones.map((hp) => ({
      id: hp.id, must: [...hp.must], forbid: [...hp.forbid],
    })),
  };
}

/* Wholesale replace (sample load): re-renders everything, drafts dropped. */
function adopt(draft) {
  state = normalizeState(draft);
  renderLines();
  renderHeadphones();
}

/* ----------------------------------------------------------------- render */

function renderLines() {
  const list = $("#line-list");
  list.innerHTML = state.lines.map((ln, idx) => `
    <li class="line-row ${ln.locked ? "is-locked" : ""} ${ln.closed ? "is-closed" : ""}">
      <input type="text" class="line-id" value="${esc(ln.id)}"
             aria-label="线路编号" placeholder="编号">
      <input type="text" class="line-src" value="${esc(ln.source)}"
             aria-label="送声话筒" placeholder="话筒">
      <span class="arrow">→</span>
      <input type="text" class="line-tgt" value="${esc(ln.targets.join("、"))}"
             aria-label="接收耳机，多个用逗号分隔" placeholder="耳机（可多个）">
      <label class="toggle" title="勾选后这条线在方案中永远不会被切断">
        <input type="checkbox" class="line-locked" ${ln.locked ? "checked" : ""}
               ${ln.closed ? "disabled" : ""}> 不能关
      </label>
      <span class="row-actions">
        ${ln.closed
          ? `<button class="btn mini" type="button" data-act="reopen">恢复</button>`
          : `<button class="btn mini" type="button" data-act="trial">试关</button>`}
        <button class="icon-btn" type="button" data-act="remove"
                title="移除这条线路">✕</button>
      </span>
    </li>`).join("");

  // Handlers resolve state.lines[idx] at event time: responses may replace
  // the state object without re-rendering rows, so closures over the old
  // line objects would silently go stale.
  list.querySelectorAll(".line-row").forEach((row, idx) => {
    row.querySelector(".line-id").addEventListener("input", (e) => {
      const ln = state.lines[idx];
      if (ln) ln.id = e.target.value;
    });
    row.querySelector(".line-src").addEventListener("input", (e) => {
      const ln = state.lines[idx];
      if (ln) ln.source = e.target.value;
    });
    row.querySelector(".line-tgt").addEventListener("input", (e) => {
      const ln = state.lines[idx];
      if (ln) ln.targets = parseNames(e.target.value);
    });
    row.querySelector(".line-locked").addEventListener("change", (e) => {
      const ln = state.lines[idx];
      if (ln) { ln.locked = e.target.checked; renderLines(); }
    });
    row.querySelectorAll("[data-act]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const ln = state.lines[idx];
        if (!ln) return;
        if (btn.dataset.act === "trial") trialClose(ln.id);
        if (btn.dataset.act === "reopen") reopenLine(ln.id);
        if (btn.dataset.act === "remove") removeLine(ln.id);
      });
    });
  });

  const open = openLines().length;
  $("#add-line").disabled = state.lines.length >= MAX_OPEN_LINES;
  $("#meta").textContent =
    `已开 ${open} / ${MAX_OPEN_LINES} 条 · 已录入 ${state.lines.length} 条`;
}

function renderHeadphones() {
  const list = $("#hp-list");
  list.innerHTML = state.headphones.map((hp, idx) => `
    <li class="hp-row">
      <div class="hp-head">
        <input type="text" class="hp-id" value="${esc(hp.id)}"
               aria-label="耳机名称" placeholder="耳机名称">
        <span style="flex:1"></span>
        <button class="btn mini" type="button" data-act="save">保存名单</button>
        <button class="icon-btn" type="button" data-act="remove-hp"
                title="移除这副耳机">✕</button>
      </div>
      <div class="hp-fields">
        <label>必听
          <input type="text" class="hp-must" value="${esc(hp.must.join("、"))}"
                 placeholder="Vocal、Kick">
        </label>
        <label>禁听
          <input type="text" class="hp-forbid" value="${esc(hp.forbid.join("、"))}"
                 placeholder="Click、GTR">
        </label>
      </div>
    </li>`).join("");

  // must/forbid 输入框是未提交的草稿：不按响应重画（见 adoptServerState），
  // 点“保存名单”时按点击那一刻的内容入队。索引在事件发生时解析，避免
  // state 被响应整体替换后闭包引用旧对象。
  list.querySelectorAll(".hp-row").forEach((row, idx) => {
    const mustInput = row.querySelector(".hp-must");
    const forbidInput = row.querySelector(".hp-forbid");
    row.querySelector(".hp-id").addEventListener("input", (e) => {
      const hp = state.headphones[idx];
      if (hp) hp.id = e.target.value;
    });
    row.querySelector('[data-act="save"]').addEventListener("click", () => {
      const hp = state.headphones[idx];
      if (!hp) return;
      enqueueSave({
        hpId: hp.id,
        must: parseNames(mustInput.value),
        forbid: parseNames(forbidInput.value),
        row, mustInput, forbidInput,
      });
    });
    row.querySelector('[data-act="remove-hp"]').addEventListener("click", () => {
      state.headphones = state.headphones.filter((_, i) => i !== idx);
      renderHeadphones();
      refresh();
    });
  });
}

function fillTrialSelect() {
  const select = $("#trial-line");
  if (!select) return;
  const usable = openLines().filter((ln) => !ln.locked);
  select.innerHTML = usable.length
    ? usable.map((ln) => `<option value="${esc(ln.id)}">${esc(ln.id)} · ${esc(ln.source)} → ${esc(ln.targets.join("、"))}</option>`).join("")
    : `<option value="">没有可试关的线路</option>`;
  $("#trial-run").disabled = !usable.length;
}

function renderResult(data) {
  const box = $("#result");
  if (!data) { box.innerHTML = ""; return; }
  if (!data.solution) {
    box.innerHTML = `<div class="summary bad"><h3>没有排到方案</h3>
      <p>请先修正录入内容再计算。</p></div>`;
    return;
  }
  const sol = data.solution;
  if (!sol.feasible) {
    box.innerHTML = `
      <div class="summary bad">
        <h3>排不出隔离方案</h3>
        <p>${esc(sol.reason || "无法完成隔离。")}</p>
        <p class="hint">可试关线路或改必听/禁听名单；只受理改后仍能完成隔离的改动。</p>
      </div>`;
    return;
  }
  const cut = data.plan || [];
  const cutIds = new Set(sol.cut);
  const rows = (data.verification || []).map((row) => `
    <tr>
      <td><strong>${esc(row.id)}</strong></td>
      <td class="mono">${esc(row.must.join("、")) || "—"}</td>
      <td class="mono">${esc(row.heard.join("、")) || "—"}</td>
      <td class="mono">${esc(row.forbid.join("、")) || "—"}</td>
      <td class="${row.ok ? "ok" : "bad"}">${row.ok ? "✔ 无串音" : "✘ 未隔离"}</td>
    </tr>`).join("");

  box.innerHTML = `
    <div class="summary">
      <h3>隔离成功 · 关 ${cut.length} 条线，保住全部必听话筒</h3>
      <p>${cut.length
        ? "关：" + cut.map((c) => `<span class="mono">${esc(c.text)}</span>`).join("；")
        : "无需关线，当前接法已经隔离。"}</p>
      <div class="chips">
        ${state.lines.map((ln) => cutIds.has(ln.id)
          ? `<span class="chip cut">关 ${esc(ln.id)}</span>`
          : `<span class="chip keep">留 ${esc(ln.id)}${ln.closed ? "（原本已关）" : ""}</span>`).join("")}
      </div>
    </div>
    <table>
      <thead><tr><th>耳机</th><th>必听</th><th>实际收到</th><th>禁听</th><th>结论</th></tr></thead>
      <tbody>${rows}</tbody>
    </table>
    <div class="trial">
      <select id="trial-line" aria-label="选择要试关的线路"></select>
      <button class="btn" type="button" id="trial-run">试关这条线</button>
      <span class="hint">关后仍能完成隔离才受理；否则保留原接法与名单。</span>
    </div>`;
  fillTrialSelect();
  $("#trial-run").addEventListener("click", () => {
    const lineId = $("#trial-line").value;
    if (lineId) trialClose(lineId);
  });
}

function setStatus(text, kind) {
  const el = $("#status");
  el.textContent = text || "";
  el.className = `status ${kind || ""}`;
}

/* ------------------------------------------------------------------- api */

async function postJSON(url, body) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  let data;
  try {
    data = await res.json();
  } catch {
    data = { ok: false, error: `服务器返回异常（HTTP ${res.status}）` };
  }
  return { status: res.status, data };
}

/* 用服务端认可的接法更新 state，但不整体重画：
   - 线路没变化就不重画线路行（保住正在编辑的线路输入）；
   - 耳机没增删/改名就不重画耳机行（保住其他耳机未提交的草稿）；
   - 刚保存的那副耳机（job）只同步“点击后没再动过”的输入框：
     受理则显示新名单，退回则回到上一次的名单；点击后又重填的内容保留。 */
function adoptServerState(data, job) {
  if (!data || !data.state) return;
  const next = normalizeState(data.state);
  const linesChanged = !state || !sameLines(state.lines, next.lines);
  const hpSetChanged = !state
    || state.headphones.length !== next.headphones.length
    || next.headphones.some((hp, i) => hp.id !== state.headphones[i].id);
  state = next;
  if (linesChanged) renderLines();
  if (hpSetChanged) renderHeadphones();
  else if (job) syncJobRow(job);
}

function syncJobRow(job) {
  if (!job.row.isConnected) return;
  const hp = state.headphones.find((h) => h.id === job.hpId);
  if (!hp) return;
  if (sameNames(parseNames(job.mustInput.value), job.must)) {
    job.mustInput.value = hp.must.join("、");
  }
  if (sameNames(parseNames(job.forbidInput.value), job.forbid)) {
    job.forbidInput.value = hp.forbid.join("、");
  }
}

function showError(data) {
  const msg = data && data.error ? data.error : "请求失败";
  setStatus(msg, "bad");
  if (data && data.state) adoptServerState(data);
}

/* --------------------------------------------------------------- actions */

async function refresh() {
  if (busy || saveRunning || !state) return;
  busy = true;
  setStatus("正在计算最少关线方案…", "work");
  try {
    const { status, data } = await postJSON("/api/solve", bodyFor());
    if (status !== 200) { showError(data); return; }
    adoptServerState(data);
    renderResult(data);
    setStatus(data.solution.feasible
      ? "已排出最少关线方案。"
      : "排不出方案，请调整接法或名单。",
    data.solution.feasible ? "ok" : "bad");
  } catch {
    setStatus("网络错误，无法计算。", "bad");
  } finally {
    busy = false;
    pumpSaves();
  }
}

async function trialClose(lineId) {
  if (busy || saveRunning || !state) return;
  busy = true;
  setStatus(`正在试关 ${lineId}…`, "work");
  try {
    const { status, data } = await postJSON("/api/trial-close",
      bodyFor({ line_id: lineId }));
    if (status === 200) {
      adoptServerState(data);
      renderResult(data);
      setStatus(data.reason || "试关已受理。", "ok");
    } else if (status === 409 && data && data.state) {
      // Rejected: server returned the untorched wiring and its plan.
      adoptServerState(data);
      renderResult(data);
      setStatus(data.reason || "试关未受理，已保留原接法。", "bad");
    } else {
      showError(data);
    }
  } catch {
    setStatus("网络错误，试关未生效。", "bad");
  } finally {
    busy = false;
    pumpSaves();
  }
}

/* 保存名单：点击即入队，不会因为上一笔没回而丢掉。队列按点击顺序逐笔
   提交，每一笔都等上一笔回复生效后再发，因此后一笔总是用前一笔处理完
   后生效的名单去核对；每笔只带点击那一刻那副耳机的必听/禁听名单。 */
function enqueueSave(job) {
  saveQueue.push(job);
  const ahead = saveQueue.length - 1 + (saveRunning ? 1 : 0);
  if (ahead > 0 || busy) {
    setStatus(
      `已记下「${job.hpId}」的名单改动，按点击顺序排在前一笔之后提交。`,
      "work");
  }
  pumpSaves();
}

function pumpSaves() {
  if (saveRunning || busy || !state) return;
  saveRunning = true;
  (async () => {
    try {
      while (saveQueue.length && !busy) {
        const job = saveQueue.shift();
        await runSave(job);
      }
    } finally {
      saveRunning = false;
      if (saveQueue.length) pumpSaves();
    }
  })();
}

async function runSave(job) {
  const rest = saveQueue.length;
  setStatus(
    `正在核对「${job.hpId}」的名单…${rest ? `（之后还有 ${rest} 笔）` : ""}`,
    "work");
  try {
    const { status, data } = await postJSON("/api/update-rules",
      bodyFor({ headphone_id: job.hpId, must: job.must, forbid: job.forbid }));
    if (status === 200) {
      adoptServerState(data, job);
      renderResult(data);
      setStatus(data.reason || "名单已更新。", "ok");
    } else if (status === 409 && data && data.state) {
      // 退回：服务端原样返回上一次的接法、方案与核对表，页面沿用。
      adoptServerState(data, job);
      renderResult(data);
      setStatus(data.reason || "名单改动未受理，已退回原名单。", "bad");
    } else {
      showError(data);
    }
  } catch {
    setStatus("网络错误，名单未改动。", "bad");
  }
}

async function reopenLine(lineId) {
  if (busy || saveRunning || !state) return;
  const line = state.lines.find((ln) => ln.id === lineId);
  if (!line) return;
  line.closed = false;
  renderLines();
  busy = true;
  setStatus(`正在恢复 ${lineId}…`, "work");
  try {
    const { status, data } = await postJSON("/api/solve", bodyFor());
    if (status !== 200) { showError(data); return; }
    adoptServerState(data);
    renderResult(data);
    setStatus(data.solution.feasible
      ? `线路 ${lineId} 已恢复，方案已重算。`
      : `线路 ${lineId} 已恢复，但当前无法隔离。`,
    data.solution.feasible ? "ok" : "bad");
  } catch {
    setStatus("网络错误，恢复未生效。", "bad");
  } finally {
    busy = false;
    pumpSaves();
  }
}

function removeLine(lineId) {
  state.lines = state.lines.filter((ln) => ln.id !== lineId);
  renderLines();
  refresh();
}

function addLine() {
  if (state.lines.length >= MAX_OPEN_LINES) return;
  const used = new Set(state.lines.map((ln) => ln.id));
  state.lines.push({
    id: nextId("L", used), source: "", targets: [], locked: false, closed: false,
  });
  renderLines();
}

function addHeadphone() {
  const used = new Set(state.headphones.map((hp) => hp.id));
  state.headphones.push({ id: nextId("HP", used), must: [], forbid: [] });
  renderHeadphones();
}

/* --------------------------------------------------------------- startup */

async function loadSample() {
  if (busy || saveRunning) return;
  saveQueue.length = 0;
  busy = true;
  setStatus("正在载入示例接法…", "work");
  try {
    const res = await fetch("/api/sample");
    const data = await res.json();
    if (data && data.state) adopt(data.state);
  } catch {
    setStatus("示例接法载入失败。", "bad");
  } finally {
    busy = false;
  }
  await refresh();
}

function clearAll() {
  if (busy || saveRunning) return;
  saveQueue.length = 0;
  state = {
    lines: [{ id: "L1", source: "", targets: [], locked: false, closed: false }],
    headphones: [{ id: "HP1", must: [], forbid: [] }],
  };
  renderLines();
  renderHeadphones();
  setStatus("已清空，请录入线路和名单。", "");
  $("#result").innerHTML = "";
}

document.addEventListener("DOMContentLoaded", async () => {
  await loadMeta();
  document.querySelector(".panel:nth-child(2) .panel-head")
    .insertAdjacentHTML("beforeend",
      `<button class="btn ghost" type="button" id="add-hp">+ 添加耳机</button>`);
  $("#add-line").addEventListener("click", addLine);
  $("#add-hp").addEventListener("click", addHeadphone);
  $("#run").addEventListener("click", refresh);

  const toolbar = document.querySelector(".toolbar");
  const demo = document.createElement("button");
  demo.className = "btn ghost";
  demo.type = "button";
  demo.textContent = "示例接法";
  demo.addEventListener("click", loadSample);
  const clear = document.createElement("button");
  clear.className = "btn ghost";
  clear.type = "button";
  clear.textContent = "清空";
  clear.addEventListener("click", clearAll);
  toolbar.append(demo, clear);

  loadSample();
});
