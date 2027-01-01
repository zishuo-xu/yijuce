"use strict";
let imported = [],
  library = [],
  showingBatch = null,
  queueTimer,
  queueRevision = 0,
  batchPlanning = false;
function confirmPrep(context, erase, count) {
  const choices = {};
  if (context) choices.clear_context = true;
  if (erase) {
    if (
      !window.confirm(
        "本次将操作手机里的小艺原生「删除对话记录」。共 " +
          count +
          " 条用例，每条开始前都会执行，可能删除已有私人对话且无法恢复。确定继续吗？",
      )
    )
      return null;
    choices.delete_history = true;
    choices.confirm_delete_history = true;
  }
  return choices;
}
function updatePrep() {
  let warning = $("eraseChat").checked;
  txt(
    "prepNote",
    warning
      ? "会删除小艺中的历史记录，可能无法恢复。"
      : $("resetCtx").checked
        ? "重置当前上下文，保留历史记录和本条用例内的追问。"
        : "默认沿用当前对话。多轮追问保持连续。",
  );
  $("prepNote").classList.toggle("warning", warning);
  setupView();
}
$("resetCtx").onchange = $("eraseChat").onchange = updatePrep;
function queueMessage(t = "") {
  txt("batchWarning", t);
}
function qbind(id, fn) {
  $(id).onclick = () =>
    Promise.resolve()
      .then(() => {
        queueMessage();
        return fn();
      })
      .catch((e) => queueMessage(e.message));
}
function openBatchModal(pane) {
  for (const id of ["composePane", "batchList", "queuePane"]) hide(id, id !== pane);
  for (const [id, active] of [
    ["composeBatch", pane === "composePane"],
    ["pastBatches", pane !== "composePane"],
  ])
    $(id).setAttribute("aria-pressed", String(active));
  if (!$("batchModal").open) $("batchModal").showModal();
  $("batchModal").scrollTop = 0;
  queueMessage();
}
function suiteRows() {
  const lines = $("batchTasks")
    .value.split(/\r?\n/)
    .map((s) => s.trim())
    .filter(Boolean)
    .map((task) => ({ task }));
  const chosen = Array.from(
    $("selectCases").querySelectorAll("input:checked"),
    (c) => library[Number(c.value)],
  );
  return [...lines, ...imported, ...chosen];
}
function updateBatchButtons() {
  if (!$("batchModal").open) return;
  const count = suiteRows().length;
  $("batchCaps").classList.toggle("caution", $("batchErase").checked);
  const controls = [
    "发送上限 " + ($("sendLimit").value || "？"),
    "出图上限 " + ($("imageLimit").value || "？"),
  ];
  if ($("batchSample").value) controls.push("已选图");
  if ($("batchClear").checked) controls.push("清除上下文");
  if ($("batchErase").checked) controls.push("每条前删除记录");
  if ($("batchVision").checked) controls.push("视觉验收");
  txt("batchCaps", controls.join(" · "));
  txt("batchConnection", queueId ? "设备执行中" : connected ? "手机已连接" : "无手机可预览");
  txt("batchCount", count + " 条用例 · 按列表顺序串行执行，超出上限会在操作前停止。");
  const working = !!(active || starting || queueId || queueBusy || batchPlanning || planning);
  $("batchPreview").disabled = working || !count || count > 100 || state.text_configured !== true;
  if (!working && count && (!connected || state.text_configured === false))
    txt(
      "batchCount",
      count +
        " 条用例 · " +
        (state.text_configured === false ? "请先配置模型，或导出用例。" : "可预览，连接手机后可运行。"),
    );
  const missing = suiteRows().some(
    (c) => needsDemoPhoto(c.demonstration) && !c.sample && !$("batchSample").value,
  );
  if (missing) txt("batchCount", count + " 条用例 · 录屏中包含选图，请在上方明确选择本次专用样图。");
  $("batchExecute").disabled = $("batchPreview").disabled || !connected || missing;
  $("exportSuite").disabled = !count || count > 100;
  $("batchExecute").textContent = queueBusy ? "正在启动…" : "运行批次";
  $("batchPreview").textContent = batchPlanning ? "解析中…" : "预览全部";
}
function changedBatch() {
  $("batchPlan").replaceChildren();
  queueMessage();
  updateBatchButtons();
}
function limits() {
  const read = (id, max) => {
    const v = $(id).valueAsNumber;
    if (!Number.isInteger(v) || v < 0 || v > max) throw Error("请核对发送和出图次数上限。");
    return v;
  };
  return { max_sends: read("sendLimit", 400), max_images: read("imageLimit", 200) };
}
function goalOnly(c) {
  const src = typeof c === "string" ? { task: c } : c;
  if (
    !src ||
    typeof src.task !== "string" ||
    !src.task.trim() ||
    src.task.length > 1200 ||
    ["steps", "script", "command", "plan"].some((k) => k in src)
  )
    throw Error("每条用例应包含 1 至 1200 字的自然语言目标，不能携带执行流程。");
  const clean = { task: src.task.trim() };
  for (const k of ["name", "sample", "inputs", "auto_import", "visual", "demonstration"])
    if (src[k] !== undefined) clean[k] = src[k];
  return clean;
}
function makeSuite() {
  const items = suiteRows().map(goalOnly);
  if (!items.length || items.length > 100) throw Error("请提供 1 到 100 条用例。");
  const chosen = $("batchSample").value;
  if (chosen) for (const c of items) if (!c.sample) c.sample = chosen;
  if ($("batchVision").checked && state.vision) for (const c of items) c.visual = true;
  return { version: 1, name: $("suiteName").value.trim() || "自然语言批量测试", cases: items, ...limits() };
}
function caseLine(c) {
  const row = el("div", "batchCase"),
    body = el("div", "caseBody");
  body.append(el("b", "", c.name || c.task.slice(0, 36)));
  if (c.task !== c.name) body.append(el("small", "", c.task));
  const opts = [
    c.sample,
    c.visual ? "图片验收" : null,
    c.demonstration ? (needsDemoPhoto(c.demonstration) ? "录屏 · 需指定样图" : "来自录屏") : null,
    c.auto_import ? "可能导入图片" : null,
    c.inputs ? "固定输入 " + c.inputs.length + " 轮" : null,
  ].filter(Boolean);
  if (opts.length) body.append(el("small", "optionInfo", opts.join(" · ")));
  row.append(body);
  if (c.inputs?.length) {
    const d = el("details");
    d.append(el("summary", "", "查看实际输入"), el("div", "fixed-text", describeInputs(c.inputs)));
    body.append(d);
  }
  return row;
}
function renderImports() {
  const box = $("importedCases");
  box.replaceChildren();
  if (imported.length) {
    const h = el("div", "row"),
      b = el("button", "link", "清空导入项");
    h.append(el("b", "", "导入的 " + imported.length + " 条目标"), b);
    box.append(h);
    bind(b, () => {
      imported = [];
      renderImports();
      changedBatch();
    });
  }
  imported.forEach((c, i) => {
    const row = caseLine(c),
      remove = el("button", "link", "移除");
    bind(remove, () => {
      imported.splice(i, 1);
      renderImports();
      changedBatch();
    });
    row.append(remove);
    box.append(row);
  });
}
async function editBatch(spec = null) {
  showingBatch = null;
  queueRevision++;
  $("batchPlan").replaceChildren();
  openBatchModal("composePane");
  $("batchOptions").open = false;
  const previous = $("batchSample").value || $("sample").value;
  $("batchSample").replaceChildren(
    new Option(state.samples?.length === 1 ? "唯一测试图" : "按各用例选择", ""),
    ...(state.samples || []).map((name) => new Option(name, name, false, name === previous)),
  );
  $("batchClear").checked = $("resetCtx").checked;
  $("batchVision").disabled = !state.vision;
  $("batchVision").checked = false;
  txt(
    "visionAvailability",
    state.vision
      ? "图片将发送给 " + state.vision + "，复杂修图可能调用两次。"
      : "请先在「模型与 API」中配置支持图片输入的模型。",
  );
  $("batchErase").checked = false;
  const last = new Set(
    Array.from($("selectCases").querySelectorAll("input:checked"), (cb) => cb.dataset.case),
  );
  library = await api("cases");
  const box = $("selectCases");
  box.replaceChildren();
  if (!library.length) box.append(el("small", "", "用例库中还没有目标。"));
  library.forEach((c, i) => {
    const row = caseLine(c);
    const cb = el("input");
    cb.type = "checkbox";
    cb.value = i;
    cb.dataset.case = c.id;
    cb.checked = !spec && last.has(c.id);
    cb.setAttribute("aria-label", "选择" + c.name);
    cb.onchange = changedBatch;
    row.prepend(cb);
    box.append(row);
  });
  if (spec) loadSuite(spec);
  updateBatchButtons();
}
function loadSuite(obj) {
  if (Array.isArray(obj)) obj = { cases: obj };
  if (
    !obj ||
    !Array.isArray(obj.cases) ||
    !obj.cases.length ||
    obj.cases.length > 100 ||
    (obj.version !== undefined && obj.version !== 1)
  )
    throw Error("测试集需要 1 至 100 条目标和受支持的版本。");
  const clean = obj.cases.map(goalOnly);
  imported = clean;
  $("batchTasks").value = "";
  $("suiteName").value = obj.name || "";
  $("sendLimit").value = obj.max_sends ?? Math.min(400, clean.length * 4);
  $("imageLimit").value = obj.max_images ?? 0;
  $("batchErase").checked = false;
  $("selectCases")
    .querySelectorAll("input")
    .forEach((c) => {
      c.checked = false;
    });
  renderImports();
  changedBatch();
}
qbind("loadSuite", () => $("suiteFile").click());
$("suiteFile").onchange = async () => {
  try {
    const f = $("suiteFile").files[0];
    if (!f) return;
    if (f.size > 2000000) throw Error("请用 2 MB 以内的 JSON 或 TXT 测试集。");
    const raw = (await f.text()).replace(/^\uFEFF/, "");
    const obj = /\.txt$/i.test(f.name)
      ? {
          name: f.name.replace(/\.txt$/i, ""),
          cases: raw
            .split(/\r?\n/)
            .map((t) => t.trim())
            .filter(Boolean),
        }
      : JSON.parse(raw);
    if (suiteRows().length && !confirm("导入会替换当前批量编辑区里的内容，继续吗？")) return;
    loadSuite(obj);
  } catch (e) {
    queueMessage(e.message);
  } finally {
    $("suiteFile").value = "";
  }
};
qbind("addExamples", () => {
  $("batchTasks").value = [$("batchTasks").value.trim(), examples[0], examples[2], examples[3]]
    .filter(Boolean)
    .join("\n");
  changedBatch();
});
qbind("exportSuite", () =>
  download(new Blob([JSON.stringify(makeSuite(), null, 2)], { type: "application/json" }), "suite.json"),
);
for (const k of [
  "suiteName",
  "batchTasks",
  "sendLimit",
  "imageLimit",
  "batchSample",
  "batchClear",
  "batchVision",
  "batchErase",
])
  $(k).addEventListener("input", changedBatch);
qbind("batchPreview", async () => {
  const body = makeSuite(),
    saved = JSON.stringify(body);
  batchPlanning = true;
  busy();
  const box = $("batchPlan");
  box.replaceChildren();
  try {
    const p = await api("batches/preview", body);
    if (JSON.stringify(makeSuite()) !== saved) return;
    const over = p.images > body.max_images || p.sends > body.max_sends;
    box.append(
      el(
        "p",
        over ? "warning" : "planCounts",
        "预览 · " +
          (p.plans.some((plan) => plan.conditional) ? "最多 " : "") +
          p.sends +
          " 次发送 · " +
          p.attachments +
          " 次附图 · " +
          p.images +
          " 次出图" +
          (over ? " · 超出上限，不能执行" : " · 未操作手机"),
      ),
    );
    box.append(el("small", "studioNote", usageLine(p.model_usage) || "本次预览没有新增模型请求。"));
    if (p.planning_groups?.requests) {
      const { requests, approved, proposed } = p.planning_groups;
      box.append(
        el(
          "small",
          "studioNote",
          `已用 ${requests} 次请求检查 ${proposed} 条候选，采用 ${approved} 条，其余已分别规划。`,
        ),
      );
    }
    const pendingVisual = p.plans
      .map((z, i) =>
        z.steps.some((step) => step[0] === "verify" && step[1] === "review") &&
        (!state.vision || !body.cases[i].visual)
          ? i + 1
          : null,
      )
      .filter(Boolean);
    if (pendingVisual.length)
      box.append(
        el(
          "p",
          "warning",
          "第 " +
            pendingVisual.join("、") +
            " 条需要视觉判断，当前配置下会标为待复核。可以先运行，再用保存的证据复验。",
        ),
      );
    if (!state.vision && body.cases.some((c) => c.visual))
      box.append(el("p", "warning", "导入用例指定了视觉验收，请先配置对应模型。"));
    p.plans.forEach((plan, i) => {
      const row = el("details");
      row.append(el("summary", "", i + 1 + ". " + (body.cases[i].name || body.cases[i].task)));
      const steps = el("div", "tray");
      showPlan(steps, plan);
      row.append(steps);
      box.append(row);
    });
    box.scrollIntoView({ block: "nearest" });
  } finally {
    batchPlanning = false;
    busy();
  }
});
function renderBatchList(container, rows) {
  container.replaceChildren();
  if (!rows.length) container.append(el("p", "empty", "还没有运行过批量测试。"));
  for (const data of rows) {
    const row = el("button", "record"),
      line = el("span", "row"),
      tag = el("span");
    badge(tag, data.status);
    line.append(
      el(
        "small",
        "",
        data.created.slice(5, 16).replace("T", " ") +
          " · " +
          data.summary.completed +
          "/" +
          data.summary.total +
          " 条",
      ),
      tag,
    );
    row.append(el("span", "clamp", data.name), line);
    bind(row, () => viewBatch(data.id));
    container.append(row);
  }
}
async function loadBatches() {
  queueRevision++;
  showingBatch = null;
  openBatchModal("batchList");
  updateBatchButtons();
  renderBatchList($("batchList"), await api("batches"));
}
function renderQueue(data) {
  showingBatch = data;
  const running = ["planning", "running"].includes(data.status),
    s = data.summary,
    c = s.counts,
    t = s.timing;
  txt("queueName", data.name);
  badge($("queueState"), data.status);
  const stats = $("queueStats");
  stats.replaceChildren();
  const seconds = (v, digits = 2) => (v == null ? "—" : Number(v).toFixed(digits) + " s");
  for (const [k, v] of [
    ["进度", s.completed + " / " + s.total],
    ["通过", c.pass],
    ["未通过", c.fail],
    ["待复核", c.review],
    ["手机操作 P95", seconds(t.interaction?.p95, 3)],
    ["批次时长", seconds(data.seconds)],
  ])
    metric(stats, k, v);
  const measured = data.items.filter(
    (r) =>
      ["pass", "fail", "review"].includes(r.status) &&
      !r.unconfirmed &&
      typeof r.stats?.interaction === "number",
  );
  const session = [
    data.spec.clear_context ? "清除上下文" : null,
    data.spec.delete_history ? "删除对话记录" : null,
  ].filter(Boolean);
  const observed =
    "已确认发送 " +
    s.sent +
    " 次" +
    (s.unconfirmed ? " · 未确认 " + s.unconfirmed + " 次" : "") +
    " · 已读到积分回执 " +
    s.credits +
    " 分";
  txt(
    "queueSummary",
    [
      measured.length
        ? "手机操作少于 4 秒 " +
          measured.filter((r) => r.stats.interaction >= 0 && r.stats.interaction < 4).length +
          " / " +
          measured.length
        : null,
      "首判覆盖 " +
        (s.first_decisions ??
          data.items.filter((r) => ["pass", "fail"].includes(r.status) && !r.unconfirmed).length) +
        " / " +
        data.items.length,
      measured.length ? "操作中位 " + seconds(t.interaction?.p50, 3) : null,
      t.total?.n ? "单条总计 P95 " + seconds(t.total.p95) : null,
      measured.length ? "操作最慢 " + seconds(t.interaction?.maximum, 3) : null,
      observed,
      data.released === false ? "批次结束时未确认 HDC 已释放" : null,
      timingWarning(data),
      usageLine(data.model_usage),
      s.early_matches ? "验收与回复复核并行 " + seconds(s.evidence_overlap) + "（" + s.early_matches + " 轮）" : null,
      s.early_discards ? "证据变化，放弃预判 " + s.early_discards + " 轮" : null,
      s.grade_overlap ? "验收与后续任务重叠 " + seconds(s.grade_overlap) : null,
      s.sensing ? sensorLine(s.sensing) : null,
      s.navigation_goals
        ? "导航 " +
          s.navigation_goals +
          " 项 · 确认返回 " +
          s.restored_goals +
          " 项 · 模型决策 " +
          s.decisions +
          " 次"
        : null,
      s.handoffs ? "前台核验 " + s.handoffs + " 次，返回小艺 " + s.returned + " 次" : null,
      s.reused_connections ? "复用 HDC 连接 " + s.reused_connections + " 次" : null,
      c.skipped ? "未启动 " + c.skipped + " 条" : null,
      session.length ? "每条开始前" + session.join("、") : null,
      data.report_error,
      ["pass", "fail", "review"].includes(data.status) ? null : data.reason,
    ]
      .filter(Boolean)
      .join("　·　"),
  );
  $("queueProgress").max = s.total;
  $("queueProgress").value = s.completed;
  hide("stopQueue", !running);
  hide("queueReuse", running);
  hide("queueCsv", running);
  hide("queueHtml", running);
  hide("queueCompare", running);
  hide("comparePane");
  hide("queueJson", running);
  const resume =
    ["stopped", "error"].includes(data.status) && data.items.some((x) => x.status === "skipped" && !x.id);
  hide("resumeQueue", !resume);
  $("resumeQueue").disabled = !connected || !!active || !!queueId || queueBusy;
  const box = $("queueItems");
  box.replaceChildren();
  for (const [idx, r] of data.items.entries()) {
    const row = el("div", "queueRow"),
      tag = el("span"),
      part = el("div", "caseBody");
    badge(tag, r.status);
    if (r.grading) tag.textContent = "验收中";
    part.append(el("b", "", String(idx + 1).padStart(2, "0") + "  " + r.name));
    if (r.unconfirmed) part.append(el("small", "warning", "未确认本次发送结果，耗时仅计至中断。"));
    if (r.stats)
      part.append(
        el(
          "small",
          "",
          "手机操作 " +
            seconds(r.unconfirmed ? null : r.stats.interaction) +
            (r.navigation_goals ? " · 决策 " + seconds(r.stats.decision) : "") +
            " · 等待 " +
            seconds(r.unconfirmed ? null : r.stats.wait) +
            " · 验收 " +
            seconds(r.stats.evaluation) +
            " · 共 " +
            seconds(r.stats.total),
        ),
      );
    if (r.reason) part.append(el("small", "", r.reason));
    row.append(tag, part);
    if (r.id) {
      const b = el("button", "link", "查看证据");
      bind(b, async () => {
        const run = await api("runs/" + r.id);
        $("batchModal").close();
        tab = "history";
        await list();
        await show(run);
        $("result").scrollIntoView({ block: "start" });
      });
      row.append(b);
    }
    box.append(row);
  }
  updateBatchButtons();
}
async function viewBatch(id) {
  const rev = ++queueRevision;
  openBatchModal("queuePane");
  if (showingBatch?.id !== id) {
    showingBatch = null;
    txt("queueName", "读取批次…");
    for (const k of ["queueStats", "queueItems", "queueSummary", "queueState"]) $(k).replaceChildren();
    for (const k of [
      "queueHtml",
      "queueCsv",
      "queueJson",
      "queueReuse",
      "queueCompare",
      "comparePane",
      "resumeQueue",
      "stopQueue",
    ])
      hide(k);
  }
  try {
    const data = await api("batches/" + id);
    if (rev === queueRevision) renderQueue(data);
  } catch (e) {
    queueMessage(e.message);
  }
}
async function followBatch(id) {
  clearTimeout(queueTimer);
  if (!id || id !== queueId) return;
  try {
    const d = await api("batches/" + id);
    if (id !== queueId) return;
    const s = d.summary;
    const finished = !["planning", "running"].includes(d.status);
    txt(
      "queueText",
      d.name + " · " + (d.status === "planning" ? "规划中" : s.completed + " / " + s.total + " 条已执行"),
    );
    hide("batchBanner", finished);
    if (finished) {
      queueId = null;
      active = null;
      busy();
    }
    if ($("batchModal").open && showingBatch?.id === id && !$("queuePane").hidden) renderQueue(d);
    if (finished) {
      if (tab === "batches" || tab === "history") await list();
      toast("批次已结束 · " + d.reason);
      return;
    }
  } catch (e) {
    txt("queueText", "暂时无法读取批次，正在重新连接。");
    hide("batchBanner", false);
  }
  queueTimer = setTimeout(() => followBatch(id), 850);
}
async function submitBatch(resume = null) {
  if (queueBusy || active || queueId || starting || !connected || batchPlanning)
    throw Error("请检查手机和当前队列状态。");
  const spec = resume ? resume.spec : makeSuite();
  const count = resume
    ? resume.items.filter((x) => x.status === "skipped" && !x.id).length
    : spec.cases.length;
  const opts = confirmPrep(
    resume ? !!spec.clear_context : $("batchClear").checked,
    resume ? !!spec.delete_history : $("batchErase").checked,
    count,
  );
  if (!opts) return;
  if (
    !resume &&
    spec.cases.some((c) => c.auto_import || c.visual) &&
    !confirm("测试集中有自动导入样图或向模型发送图片的选项，是否按所选用例执行？")
  )
    return;
  queueBusy = true;
  busy();
  try {
    const resp = resume
      ? await api("batches/" + resume.id + "/resume", { execute: true, ...opts })
      : await api("batches", { ...spec, ...opts, execute: true, request_id: crypto.randomUUID() });
    queueId = resp.id;
    $("batchErase").checked = false;
    busy();
    tab = "batches";
    await viewBatch(queueId);
    followBatch(resp.id);
    await list();
  } catch (e) {
    try {
      const s = await api("state");
      if (s.batch) {
        queueId = s.batch;
        followBatch(queueId);
      }
    } catch {}
    throw e;
  } finally {
    queueBusy = false;
    busy();
  }
}
async function stopBatch(id) {
  if (!id) return;
  await api("batches/" + id + "/stop", {});
  txt("queueText", "正在停止，不会自动重发已启动的用例。");
  if ($("batchModal").open) queueMessage("已请求停止队列，之前发出的指令无法撤回。");
}
bind("openBatch", () => (queueId ? viewBatch(queueId) : editBatch()));
bind("queueGo", () => viewBatch(queueId));
bind("queueStop", () => stopBatch(queueId));
bind("batchTab", () => {
  tab = "batches";
  return list();
});
qbind("pastBatches", loadBatches);
qbind("composeBatch", () => editBatch());
qbind("closeBatch", () => $("batchModal").close());
qbind("batchExecute", () => submitBatch());
qbind("resumeQueue", () => submitBatch(showingBatch));
qbind("stopQueue", () => stopBatch(showingBatch?.id));
qbind("queueReuse", () => editBatch(showingBatch.spec));
let compareRevision = 0;
async function showComparison(base) {
  const id = showingBatch.id;
  const rev = queueRevision;
  const request = ++compareRevision;
  const result = await api("batches/" + id + "/compare" + (base ? "/" + encodeURIComponent(base) : ""));
  if (id !== showingBatch?.id || rev !== queueRevision || request !== compareRevision) return;
  const choices = result.baselines || [];
  hide("compareChoices", choices.length < 2);
  $("compareSelect").replaceChildren(
    ...choices.map(
      (item) =>
        new Option(
          item.created.replace("T", " ").slice(0, 19) + (item.complete ? " · 连续" : " · 中断或缺证"),
          item.id,
        ),
    ),
  );
  $("compareSelect").value = result.before.id;
  const { before: a, after: b, paired: count, total } = result;
  const sec = (s) => (s == null ? "—" : s.toFixed(2) + " s");
  txt("compareBase", "基线 " + a.created.replace("T", " ").slice(0, 19) + " · " + count + " 对有可比耗时");
  const summary = $("compareSummary");
  summary.replaceChildren();
  const pair = (field, of) => a[field] + "/" + of + " → " + b[field] + "/" + of;
  const speed = (key, digits) => {
    const fmt = (side) => side.interaction[key].toFixed(digits) + " s";
    return count ? fmt(a) + " → " + fmt(b) : "无可比耗时";
  };
  for (const [label, value] of [
    ["操作少于 4 秒", count ? pair("under_4s", count) : "无可比耗时"],
    ["手机操作 P95", speed("p95", 3)],
    ["操作中位", speed("p50", 3)],
    ["首判覆盖", pair("first_decisions", total)],
    ["测试通过", pair("pass", total)],
    ["批次时长", sec(a.seconds) + " → " + sec(b.seconds)],
  ])
    metric(summary, label, value);
  const parts = [];
  if (count) parts.push("手机操作最慢 " + speed("maximum", 3) + "。");
  if (a.total_time?.n && b.total_time?.n)
    parts.push("单条总计 P95 " + sec(a.total_time.p95) + " → " + sec(b.total_time.p95) + "。");
  for (const [label, side] of [
    ["基线", a],
    ["本次", b],
  ]) {
    const detail = Object.entries(side.counts || {})
      .filter(([, n]) => n > 0)
      .map(([status, n]) => (labels[status] || status) + " " + n);
    if (detail.length) parts.push(label + " " + detail.join("、") + "。");
    if (side.released === false) parts.push(label + "批次结束时未确认 HDC 已释放。");
    if (side.clock_gap) parts.push(label + "存在计时差异，请核对原批次的系统时钟和程序计时。");
    if (side.model_usage?.calls) parts.push(label + " " + usageLine(side.model_usage) + "。");
    if (side.continuations?.length)
      parts.push(
        label +
          "原批通过 " +
          side.original_pass +
          "/" +
          total +
          "，已纳入 " +
          side.continuations.length +
          " 次接续。保留原异常，执行时间不含中间间隔。",
      );
  }
  txt("compareParts", parts.join(" "));
  $("compareExport").dataset.base = a.id;
  hide("comparePane", false);
}
qbind("queueCompare", () => showComparison());
$("compareSelect").onchange = () =>
  showComparison($("compareSelect").value).catch((e) => queueMessage(e.message));
qbind("compareExport", async () => {
  const id = showingBatch.id;
  const base = $("compareExport").dataset.base;
  if (!base) return;
  download(
    await api("batches/" + id + "/compare/" + base + ".html", undefined, true),
    "一句测-对比-" + id + ".html",
  );
});
qbind("queueHtml", async () => {
  const id = showingBatch.id;
  download(await api("batches/" + id + "/report.html", undefined, true), "一句测-批次-" + id + ".html");
});
qbind("queueCsv", async () => {
  const id = showingBatch.id;
  download(await api("batches/" + id + "/report.csv", undefined, true), "batch-" + id + ".csv");
});
qbind("queueJson", () =>
  download(
    new Blob([JSON.stringify(showingBatch, null, 2)], { type: "application/json" }),
    "batch-" + showingBatch.id + ".json",
  ),
);
function percent(v) {
  return v == null ? "—" : (100 * v).toFixed(1) + "%";
}
async function displayLearning(body) {
  try {
    const d = await api("learning", body),
      score = d.score;
    $("learnSwitch").checked = d.enabled;
    const stats = $("learnStats"),
      acc = $("learnAccuracy");
    stats.replaceChildren();
    acc.replaceChildren();
    metric(stats, "已学习的界面结构", d.layouts + " 种");
    metric(stats, "本次启动的导航提示", (d.navigation_hints || 0) + " 条");
    for (const [k, n] of [
      ["text", "文字回复"],
      ["image", "图片结果"],
      ["state", "前台切换"],
    ]) {
      const sample = d.waits[k];
      metric(stats, n, sample ? sample.median.toFixed(2) + " s · " + sample.n + " 次" : "暂无观测");
    }
    metric(acc, "判定一致", score.correct + " / " + score.judged);
    metric(acc, "一致率", percent(score.accuracy));
    metric(acc, "覆盖率", percent(score.coverage));
    txt(
      "learnMore",
      "可复核 " +
        score.eligible +
        " 条 · 误放行 " +
        score.false_pass +
        " · 误拒绝 " +
        score.false_fail +
        " · 待复核 " +
        score.abstained +
        " · 未取得结论 " +
        score.unavailable,
    );
    txt("learnError", "");
  } catch (e) {
    txt("learnError", e.message);
  }
}
bind("insights", async () => {
  $("learnModal").showModal();
  await displayLearning();
});
bind("closeLearn", () => $("learnModal").close());
$("learnSwitch").onchange = () => displayLearning({ enabled: $("learnSwitch").checked });
bind("resetLearning", () => {
  if (confirm("仅清空控件识别和等待统计，保留用例与测试报告。")) return displayLearning({ clear: true });
});
$("revisit").ontoggle = async () => {
  if (!$("revisit").open || !current) return;
  const id = current.id;
  try {
    const ref = (await api("references")).find((x) => x.id === id);
    if (current?.id !== id) return;
    $("reference").value = ref?.label || "";
    txt("refHint", ref?.source === "independent_review" ? "独立复核 · 助手" : ref ? "已标注" : "");
  } catch (e) {
    txt("refHint", e.message);
  }
};
bind("setReference", async () => {
  const id = current.id;
  await api("runs/" + id + "/reference", { label: $("reference").value || null });
  if (current.id === id) txt("refHint", $("reference").value ? "复核结论已保存" : "已撤销标注");
});
bind("reviewRun", async () => {
  const id = current.id;
  $("reviewRun").disabled = true;
  txt("reviewOut", "正在读取保存的证据…");
  try {
    const v = await api("runs/" + id + "/recheck", {
      semantic: $("reviewText").checked,
      visual: $("reviewVision").checked,
    });
    if (current.id === id)
      txt(
        "reviewOut",
        [
          labels[v.status] + " · " + v.seconds + " s",
          v.recovered ? "使用补取的完整预览" : null,
          v.reason,
          v.lineage?.reason && !v.reason?.includes(v.lineage.reason)
            ? "前后图关联　" + v.lineage.reason
            : null,
        ]
          .filter(Boolean)
          .join("　"),
      );
  } catch (e) {
    if (current.id === id) txt("reviewOut", e.message);
  } finally {
    $("reviewRun").disabled = false;
  }
});
