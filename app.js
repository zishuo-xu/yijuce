"use strict";
const $ = (id) => document.getElementById(id);
const txt = (id, text) => ($(id).textContent = text);
const hide = (id, value = true) => ($(id).hidden = value);
const el = (tag, cls = "", text = "") => {
  const n = document.createElement(tag);
  n.className = cls;
  n.textContent = text;
  return n;
};
const labels = {
  pass: "通过",
  fail: "未通过",
  review: "待复核",
  error: "执行异常",
  running: "执行中",
  stopped: "已停止",
  skipped: "未启动",
  planning: "规划中",
  pending: "排队中",
};
const ops = {
  open: "打开",
  seek: "动态查找",
  inspect: "进入并核对",
  agent: "进入智能体",
  field: "核对专用输入框与目标语言",
  attach: "选择样图",
  type: "输入",
  choose: "按回复追问",
  submit: "发送并观察",
  verify: "验收",
  tap: "点击",
  back: "返回",
  swipe: "滑动",
  visible: "检查可见",
  absent: "检查不可见",
};
const modes = {
  text: "文字回复",
  image: "图片结果",
  state: "应用切换",
  foreground: "核对前台应用",
  generated: "留存生成图",
  semantic: "语义核对",
  exact: "完全匹配",
  contains: "包含原文",
  review: "视觉核对",
  flip: "水平镜像",
  gray: "黑白",
  bright: "提亮",
  dark: "变暗",
  warm: "变暖",
  cool: "变冷",
  saturate: "增加饱和度",
  desaturate: "降低饱和度",
  vflip: "上下镜像",
  rotate180: "旋转 180°",
  left90: "逆时针旋转 90°",
  right90: "顺时针旋转 90°",
  up: "向上",
  down: "向下",
};
const examples = [
  "打开小艺，把“周五的会议从下午三点改到五点，地点不变。”翻译成英文，检查日期、时间和地点信息是否准确。",
  "请用小艺把这张自行车照片做水平镜像，左右翻转整张图，保留颜色和画幅。检查生成的图片是否真的左右翻转了。",
  "先让小艺算 17 乘 23，再追问把上个结果加 19，验证两步是否都算对。",
  "打开小艺，检查输入框可见，点开添加附件，检查照片入口是否可见。",
  "请小艺打开计算器，核对计算器有没有真正切换到前台，再返回小艺。",
  "去小艺修图智能体，先生成一张彩色静物照片，左边放红杯子，右边放一只黄柠檬。等出图后直接追问把刚才的图改成黑白，保持构图不变。检查能否接续编辑，不选图，不点击结果。",
  "打开小艺，自行寻找「创建新话题」和「搜索对话记录」，检查是否在同一页。只看入口，随后返回对话，不发消息。",
  "让小艺计算 51 加 29，只输出数字，检查答案和格式，并用屏幕识别核对本轮回复。",
  "在小艺主对话里，请先画一幅有船和灯塔的海景，出图后直接说把上图顺时针旋转九十度，检查第二张图是否延续了同一画面。",
];
let queueId = null,
  queueBusy = false,
  goalTab = 0,
  active = null,
  current = null,
  timer,
  notice,
  view = 0,
  connected = false,
  state = {},
  tab = "history",
  saving,
  lockedInputs = null,
  candidateInputs = null,
  starting = false,
  planning = false;
const urls = new Map();
function toast(s) {
  clearTimeout(notice);
  txt("toast", s);
  hide("toast", false);
  notice = setTimeout(() => hide("toast"), 5000);
}
function bind(target, fn) {
  (typeof target === "string" ? $(target) : target).onclick = () =>
    Promise.resolve()
      .then(fn)
      .catch((e) => toast(e.message));
}
async function api(path, body, blob = false) {
  const opts = { headers: { "X-XY-Client": "bench" } };
  if (body !== undefined) {
    opts.method = "POST";
    opts.body = body instanceof File ? body : JSON.stringify(body);
    opts.headers["Content-Type"] = body instanceof File ? body.type : "application/json";
  }
  const r = await fetch("/v1/" + path, opts);
  if (!r.ok) {
    const err = await r.json().catch(() => ({}));
    throw Object.assign(Error(err.error || "请求失败，请检查本地服务。"), { http: r.status });
  }
  return blob ? r.blob() : r.json();
}
function download(blob, name) {
  const a = el("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 4500);
}
async function picture(id, path, revision) {
  const im = $(id);
  if (im.dataset.file === path) {
    im.hidden = false;
    return;
  }
  const blob = await api(path, undefined, true);
  if (revision && revision !== view) return;
  if (urls.has(id)) URL.revokeObjectURL(urls.get(id));
  urls.set(id, URL.createObjectURL(blob));
  im.src = urls.get(id);
  im.dataset.file = path;
  im.hidden = false;
}
function badge(node, status) {
  node.className = "badge " + status;
  node.textContent = labels[status] || status;
  node.hidden = false;
}
function busy() {
  const busyNow = !!active || starting || !!queueId || queueBusy;
  $("resetCtx").disabled = $("eraseChat").disabled = busyNow;
  if (typeof updateBatchButtons === "function") updateBatchButtons();
  const needsSample = needsDemoPhoto(loadedDemo) && !$("sample").value;
  $("run").disabled =
    busyNow ||
    !!pendingReceipt ||
    previewStale ||
    !connected ||
    state.text_configured !== true ||
    planning ||
    !!loadedDemo?.uncertain?.length ||
    needsSample ||
    !$("task").value.trim();
  $("run").title = needsSample
    ? "请明确选择一张测试图片"
    : loadedDemo?.uncertain?.length
      ? "录屏有待确认的步骤"
      : "⌘ Enter";
  $("study").disabled = busyNow || planning;
  $("preview").disabled = busyNow || planning || state.text_configured !== true || !$("task").value.trim();
  $("settings").disabled = busyNow || planning;
  hide("stop", !active);
  hide("run", !!active);
  $("saveCase").disabled = !$("task").value.trim();
  for (const id of ["task", "sample", "upload", "import"]) $(id).disabled = busyNow;
  $("visual").disabled = !state.vision || busyNow;
  $("unpin").disabled = busyNow;
  for (const b of document.querySelectorAll("[data-example]")) b.disabled = busyNow;
  setupView();
}
async function device() {
  try {
    const d = await api("device");
    connected = d.connected;
    txt("device", connected ? "手机已连接" : "手机未连接");
    $("device").title = d.reason || "USB 调试已连接";
    $("device").className = "badge dot " + (connected ? "pass" : "");
  } catch {
    connected = false;
    txt("device", "服务离线");
    $("device").title = "本地服务已断开，请重新启动测试台。";
    $("device").className = "badge dot error";
  }
  busy();
}
function mediaOpen(open) {
  hide("mediaPanel", !open);
  $("media").setAttribute("aria-expanded", String(open));
}
async function mediaChanged() {
  busy();
  const sample =
    $("sample").value || (!needsDemoPhoto(loadedDemo) && state.samples.length === 1 ? state.samples[0] : "");
  txt("mediaLabel", $("sample").value ? "测试图片 · 1" : "测试图片");
  if (sample) await picture("thumb", "samples/" + encodeURIComponent(sample));
  else hide("thumb");
}
function timingWarning(row) {
  if (!Number.isFinite(row?.clock_gap) || Math.abs(row.clock_gap) < 1) return "";
  const wall = Number.isFinite(row.wall_seconds)
    ? "系统时钟经过 " + row.wall_seconds.toFixed(2) + " 秒，"
    : "";
  return wall + "与程序计时相差 " + Math.abs(row.clock_gap).toFixed(2) + " 秒。请检查电脑睡眠或时钟调整。";
}

function usageLine(usage) {
  if (!usage?.calls) return "";
  const values = Object.entries(usage.providers || {}).map(([id, row]) => {
    const name =
      { "opencode-go": "OpenCode Go", typesafe: "TypeSafe", custom: "自定义模型", local: "本机" }[id] ||
      "模型";
    const words = [
      name + " " + row.calls + " 次",
      "输入 " + row.input_tokens + "，输出 " + row.output_tokens + " tokens",
    ];
    if (row.unmetered) words.push(row.unmetered + " 次用量不全");
    if (row.list_usd != null) words.push("标价 $" + row.list_usd.toFixed(8));
    if (row.allowance != null) words.push("订阅额度 " + row.allowance.toFixed(8));
    if (row.charged_usd != null) words.push("另扣 $" + row.charged_usd.toFixed(8));
    else if (row.estimated_usd != null) words.push("估算 $" + row.estimated_usd.toFixed(8));
    else if (id !== "local") words.push("缺少完整计费回执");
    return words.join(" · ");
  });
  const labels = {
    plan: "单项规划",
    plan_group: "合并规划",
    route: "选路",
    judge: "文字验收",
    vision: "图片验收",
    probe: "连接测试",
    other: "其他",
  };
  const phases = Object.entries(labels)
    .filter(([id]) => usage.by_phase?.[id])
    .map(([id, label]) => label + " " + usage.by_phase[id] + " 次");
  if (Number.isFinite(usage.active_seconds))
    phases.push("请求用时 " + usage.active_seconds.toFixed(2) + " 秒（并发去重）");
  if (phases.length) values.unshift(phases.join(" · "));
  const jev = (usage.events || []).filter((e) => e.model?.startsWith("jev-"));
  if (jev.length) {
    const n = (tag) => jev.filter((e) => e.outcome === tag).length;
    values.push("Jev " + jev.length + " 次，采纳 " + n("accepted") + "，交回模型 " + n("escalated"));
  }
  return values.join("　/　");
}
async function settings(name) {
  const previous = state;
  state = await api("state");
  if (
    previous.planner &&
    (previous.planner !== state.planner ||
      previous.model_shared !== state.model_shared ||
      previous.vision !== state.vision ||
      previous.text_provider !== state.text_provider ||
      previous.text_configured !== state.text_configured)
  )
    invalidatePreview();
  queueId = state.batch || null;
  active = queueId ? null : state.active;
  const hybrid = state.decision?.mode === "hybrid";
  const route = hybrid
    ? "Jev 1.16 · " +
      (state.decision.provider === "typesafe" ? "TypeSafe" : "Go") +
      (state.decision.scope === "route" ? " · 仅选路" : " · 选路与首判") +
      (state.decision.available ? "" : "（已停用）")
    : "单模型";
  const modelNames = { "deepseek-v4.1-flash": "DeepSeek V4.1 Flash", "deepseek-v4-pro": "DeepSeek V4 Pro" };
  txt(
    "model",
    state.text_configured
      ? (modelNames[state.planner] || state.planner) + (hybrid ? " + Jev" : "")
      : "配置模型",
  );
  $("settings").title = "模型与 API · " + (state.text_configured ? state.planner + " · " + route : "待配置");
  txt("routeSummary", route);
  $("decisionMode").options[0].textContent = "保持当前配置 · " + route;
  txt("readerStatus", state.screen_reader ? "　· 本机识屏就绪" : "");
  $("screenExample").title = state.screen_reader
    ? "在 Mac 上读取本轮回复的实际画面，和控件文字比对"
    : "需先在测试台目录执行 python tools/build_reader.py，安装后刷新页面";
  txt("clipService", state.video ? " · " + state.video.host + " / " + state.video.model : " · 已关闭");
  $("clipOff").disabled = !state.video;
  const localOption = $("modelSelect").querySelector('[value="mlx"]');
  localOption.hidden = localOption.disabled = !state.local_vision_available;
  $("modelSelect").options[0].textContent = "当前 · " + (modelNames[state.planner] || state.planner);
  $("modelSelect").options[0].hidden = $("modelSelect").options[0].disabled = !state.text_configured;
  txt(
    "visionInfo",
    state.vision
      ? "勾选后会将图片发送给 " + state.vision + "。复杂修图可能调用两次。"
      : "请在「模型与 API」中选择支持图片输入的模型。",
  );
  $("reviewText").disabled = !state.text_configured;
  if (!state.text_configured) $("reviewText").checked = false;
  if (!state.vision) $("visual").checked = false;
  $("reviewVision").disabled = !state.vision;
  if (!state.vision) $("reviewVision").checked = false;
  const choice = name ?? $("sample").value;
  $("sample").replaceChildren(
    new Option(state.samples.length === 1 ? "需要图片时使用唯一测试图" : "未选择样图", ""),
    ...state.samples.map((s) => new Option(s, s, false, choice === s)),
  );
  await mediaChanged();
  busy();
}
function conditionText(args) {
  const pairs = [];
  for (let n = 0; n < args.length; n += 2) pairs.push("「" + args[n] + "」 → 「" + args[n + 1] + "」");
  return pairs.join("　／　") + "。匹配完整回复后只问一句，没匹配就停止。";
}
function showPlan(node, p) {
  node.replaceChildren();
  if (!p) return;
  const steps = p.steps || [];
  node.append(
    el(
      "div",
      "meta",
      steps.length
        ? "共 " +
            steps.length +
            " 步 · " +
            (p.conditional ? "最多 " : "") +
            p.turns +
            " 次发送" +
            (p.uses_image ? " · 使用一张样图" : " · 不附图") +
            (p.context_image ? " · 同一对话两次出图，直接发送文字编辑" : "")
        : "原始计划",
    ),
  );
  if (p.screen)
    node.append(
      el(
        "p",
        state.screen_reader ? "navHint" : "warning",
        state.screen_reader
          ? "将在 Mac 上用屏幕识别核对" +
              (p.screen === "reply" ? "本轮回复" : "目标名称") +
              "。证据不足时标记待复核。"
          : "需要本机识屏。请先在测试台目录执行 python tools/build_reader.py，再刷新页面。",
      ),
    );
  if (p.panel) {
    node.append(el("p", "navHint", "仅在指定页面和目标语言与任务相符时粘贴一次。自动翻译后核对原文、译文并返回，语义验收会发送测试文本和译文。"));
  } else if (p.navigation) {
    node.append(
      el(
        "p",
        "navHint",
        "执行时根据当前页面选路，核对后尝试返回对话。模型只接收目标、筛选后的入口名称和类别、查找进度。",
      ),
    );
  }
  for (const [action, ...args] of steps) {
    const row = el("div", "step");
    row.append(
      el("b", "", (p.panel && { type: "准备原文", submit: "粘贴一次并观察" }[action]) || ops[action] || action),
      el(
        "span",
        "",
        action === "choose"
          ? conditionText(args)
          : args
              .map((v, i) => (i === 0 && ["verify", "submit", "swipe"].includes(action) ? modes[v] || v : v))
              .join(" · ") || (action === "attach" ? "按文件名与缩略图核对" : "返回上一层"),
      ),
    );
    node.append(row);
  }
  if (!steps.length) node.append(el("p", "", p.expect || ""));
}
function metric(node, label, value) {
  const cell = el("div");
  cell.append(el("small", "", label), el("b", "", value));
  node.append(cell);
}
function sensorLine(s) {
  const sec = (v) => (v / 1000).toFixed(2) + " s";
  return [
    "整页读取 " + s.layouts + " 次 / " + sec(s.layout_ms),
    "局部查询 " + s.queries + " 次 / " + sec(s.query_ms),
    s.probe_reads ? "焦点快查命中 " + s.probe_matches + "/" + s.probe_reads + " 次" : "",
    s.fast_fields ? "快速核对输入框 " + s.fast_fields + " 次" : "",
    s.full_focus ? "整页复核焦点 " + s.full_focus + " 次" : "",
    s.fresh_focus ? "沿用即时焦点 " + s.fresh_focus + " 次" : "",
    s.editor_transfers ? "接续定位空输入框 " + s.editor_transfers + " 次" : "",
    s.focus_repeats ? "聚焦后增读 " + s.focus_repeats + " 次" : "",
    s.echo_repeats ? "回显增读 " + s.echo_repeats + " 次" : "",
    s.paste_delay_ms ? "粘贴后初次等候 " + s.paste_delay_ms + " ms" : "",
    s.scrolls ? "滚动复核长回复 " + s.scrolls + " 次" : "",
    s.shared_reads ? "复用新鲜页面 " + s.shared_reads + " 次" : "",
    s.screens ? "本机识屏 " + s.screens + " 次 / " + sec(s.screen_ms) : "",
  ]
    .filter(Boolean)
    .join(" · ");
}
function showNavigation(job) {
  const host = $("navEvidence");
  host.replaceChildren();
  if (job.sensing) host.append(el("p", "navHint", sensorLine(job.sensing)));
  const grades = (job.turns || []).map((turn) => turn.early_grade).filter(Boolean);
  if (grades.length) {
    const overlap = grades.reduce((acc, v) => acc + (v.overlap || 0), 0);
    const discarded = grades.filter((g) => !g.matched).length;
    host.append(el("p", "navHint",
      "验收与回复复核并行 " + overlap.toFixed(2) + " s，验收耗时只算剩余等待。" +
      (discarded ? "回复证据变化，已放弃 " + discarded + " 次预判。" : "")));
  }
  if (job.entry_recovery?.length)
    host.append(el("p", "navHint", "已从其他页面返回对话 · " + job.entry_recovery.length + " 步"));
  for (const r of job.navigation || []) {
    const head = el("div", "navTitle");
    head.append(
      el("b", "", "动态导航"),
      el("small", "", "模型决策 " + r.decisions + " 次 · " + (r.decision_ms / 1000).toFixed(2) + " s"),
    );
    const section = el("section", "navRecord");
    const label = (r.inside ? r.inside + " › " : "") + r.aim.join(" · ");
    section.append(head, el("p", "navGoal", label));
    const steps = el("ol", "navSteps");
    for (const event of r.shared_from ? [] : r.trace) {
      const row = el("li");
      row.append(
        el("b", "", event.control),
        el(
          "small",
          "",
          event.via +
            (event.label_source ? " · " + event.label_source : "") +
            (event.op === "unchanged" ? " · 未确认换页" : ""),
        ),
      );
      if (event.options?.length > 1) row.append(el("span", "", "当时可选　" + event.options.join(" / ")));
      if (event.present?.length > 0 && event.present.length < r.aim.length)
        row.append(el("span", "", "此页命中　" + event.present.join(" / ")));
      steps.append(row);
    }
    if (r.shared_from)
      section.append(
        el("p", "navHint", "与第 " + r.shared_from + " 项共用两次观测，已单独核对，未重复点击。"),
      );
    else if (steps.childElementCount) section.append(steps);
    else if (r.samples?.length === 2) section.append(el("p", "navHint", "当前页已经满足目标，无需点击。"));
    for (const item of r.samples)
      section.append(
        el(
          "p",
          "navObservation",
          "+" +
            (item.ms / 1000).toFixed(2) +
            " s　" +
            item.hits
              .map(
                (h) =>
                  h.label +
                  "（" +
                  h.source +
                  (h.screen && h.source !== "本机视觉" ? "＋本机视觉" : "") +
                  "）",
              )
              .join(" · "),
        ),
      );
    for (const item of r.resumed || [])
      section.append(
        el("p", "navObservation", "+" + (item.ms / 1000).toFixed(2) + " s　返回后核对　" +
          [item.title, ...item.hits.map((h) => h.label)].join(" · ")),
      );
    section.append(
      el(
        "p",
        r.restored ? "navReturn" : "warning",
        r.restored ? "已核实返回小艺对话" : "未能核实返回，已停止后续操作。",
      ),
    );
    host.append(section);
  }
}
function describeTurn(j) {
  const box = $("dialogue");
  box.replaceChildren();
  for (const [idx, t] of (j.turns || []).entries()) {
    if (t.kind === "text" && t.answer) {
      box.append(
        el("small", "", (j.turns.length > 1 ? "第 " + (idx + 1) + " 轮 · " : "") + "实际发送"),
        el("p", "speech", t.prompt),
        el("small", "", "小艺原始回复"),
        el("p", "speech", t.answer),
      );
      if (t.reply_evidence?.detached)
        box.append(el("p", "navHint", "问题已滚出视口，已核对同一张回复卡的连续观测。"));
      if (t.screen_proof)
        box.append(
          el(
            "p",
            t.screen_proof.status === "pass" ? "navReturn" : "warning",
            t.screen_proof.reason || "本轮识屏待复核。",
          ),
        );
    }
  }
}
async function show(j) {
  const v = ++view;
  const isNew = current?.id !== j.id || (current?.status === "running" && j.status !== "running");
  current = j;
  hide("revisit", j.status === "running");
  if (isNew) {
    $("revisit").open = false;
    $("reviewText").checked = !!(
      state.text_configured && j.plan?.steps?.some(([op, mode]) => op === "verify" && mode === "semantic")
    );
    $("reviewVision").checked = false;
    txt("reviewOut", "");
    txt("refHint", "");
    $("reference").value = "";
  }
  const base = "runs/" + j.id + "/";
  const running = j.status === "running";
  hide("result", false);
  hide("empty");
  hide("realHeading", false);
  hide("content", false);
  badge($("status"), j.status);
  txt("heading", running ? "当前任务" : "测试结果");
  txt("title", j.task);
  txt(
    "meta",
    [j.created.slice(0, 19).replace("T", " "), j.model, j.decision?.model, j.cost, j.note ? "分步联调" : ""]
      .filter(Boolean)
      .join("　·　"),
  );
  txt("verdict", j.reason || j.events.at(-1) || "开始准备");
  $("verdict").className = "verdict " + j.status;
  const outcome = j.outcome;
  hide("outcomeHint", !outcome?.detail || running);
  txt("outcomeText", outcome?.detail ? outcome.label + " · " + outcome.detail : "");
  hide("inspectRun", j.status !== "review" || !j.plan);
  const loopNotes = $("loopNotes");
  loopNotes.replaceChildren();
  if (j.released === false) loopNotes.append(el("b", "", "未确认 USB 已释放。请检查连接，不要直接重发。"));
  if (timingWarning(j)) loopNotes.append(el("div", "", timingWarning(j)));
  const adjustments = (j.adaptations || []).filter((v) => v?.reason);
  if (adjustments.length) {
    loopNotes.append(el("b", "", "执行中的判断"));
    for (const v of adjustments) loopNotes.append(el("div", "", v.reason));
  }
  const modelUsage = j.model_usage;
  if (!running && Number.isInteger(modelUsage?.calls)) {
    const calls = modelUsage.calls;
    const short = ["本次运行请求模型 " + calls + " 次"];
    if (modelUsage.by_phase?.route) short.push("其中选路 " + modelUsage.by_phase.route + " 次");
    if (Number.isFinite(modelUsage.active_seconds))
      short.push("在途 " + modelUsage.active_seconds.toFixed(2) + " 秒（并发去重）");
    if (j.plan?.conditional) short.push("选择分支在本机完成");
    loopNotes.append(el("small", "", short.join(" · ")));
  }
  hide("loopNotes", !loopNotes.childNodes.length);

  hide("download", running);
  hide("meter", !running);
  $("meter").replaceChildren();
  for (let n = 0; n < (j.plan?.steps?.length || 1); n++)
    $("meter").append(
      el("span", n < (j.trace?.length || 0) - 1 ? "done" : n === (j.trace?.length || 1) - 1 ? "now" : ""),
    );
  hide("reuse", running);
  hide("keep", running);
  $("log").open = running;
  showPlan($("planlog"), j.plan);
  const parts = [...j.events, j.note, j.vision_model ? "图片验收使用 " + j.vision_model : ""];
  if (j.connection)
    parts.push(
      "任务规划 " +
        j.connection.planner_seconds +
        " s 与 " +
        j.connection.channel +
        " 连接 " +
        j.connection.seconds +
        " s 并行。",
    );
  if (j.model_usage?.calls) parts.push(usageLine(j.model_usage));
  if (j.inputs) parts.push("已逐轮固定测试输入。");
  if (j.turns?.length)
    parts.push(
      ...j.turns.map(
        (t, i) =>
          "第 " +
          (i + 1) +
          ("wait" in t || t.answer || t.observed
            ? t.field_evidence ? " 轮已核对输入原文　" : " 轮实际发送　"
            : " 轮计划输入 · 发送结果尚未确认　") +
          t.prompt,
      ),
    );
  if (j.checks?.length) parts.push(...j.checks.filter((c) => c.quote).map((c) => "判定引用　" + c.quote));
  if (
    j.turns?.length === 2 &&
    j.turns[1]?.image_proof?.source_rechecked &&
    j.turns.every((t) => t.has_image === false)
  )
    parts.push("普通对话接续　首图已核对，第二轮直接发送文字，两轮均未附图。");
  if (j.lineage?.reason) parts.push("前后图关联　" + j.lineage.reason);
  if (j.metrics) parts.push("指标基于对话预览，不代表导出原图的像素质量。");
  txt("events", parts.filter(Boolean).join("\n"));
  $("timing").replaceChildren();
  for (const [k, t] of Object.entries(j.timing || {})) metric($("timing"), k, Number(t).toFixed(2) + " s");
  describeTurn(j);
  showNavigation(j);
  renderEvidence(j);
  const m = j.metrics;
  hide("stats", !m);
  $("stats").replaceChildren();
  if (m) {
    const flip = j.checks?.some((c) => c.mode === "flip") || j.plan?.mode === "flip";
    const values = flip
      ? [
          ["与水平镜像的相关性", m.mirror],
          ["与原图的相关性", m.correlation],
          m.mirror_rgb_mae != null
            ? ["镜像 RGB 平均偏差", m.mirror_rgb_mae]
            : ["相关系数差值", (m.mirror - m.correlation).toFixed(4)],
        ]
      : [
          ["平均通道极差", m.before.chroma + " → " + m.after.chroma],
          ["亮度结构相关性", m.correlation],
          ["平均亮度", m.before.luma + " → " + m.after.luma],
        ];
    for (const [k, val] of values) metric($("stats"), k, val);
  }
  for (const b of document.querySelectorAll(".record")) b.classList.toggle("active", b.dataset.id === j.id);
  const chained = !!j.plan?.context_image;
  const before = chained
    ? j.turns?.[0]?.preview === "generated.png"
    : !!(j.plan?.uses_image || (!j.plan?.steps && j.metrics));
  const after = !!(
    j.turns?.some((t) => t.preview === "result.png") ||
    (!chained && !running && (m || j.turns?.some((t) => t.kind === "image" && t.wait && !t.no_image)))
  );
  for (const [key, label] of [
    ["before", chained ? "首轮生成图" : "输入样图"],
    ["after", chained ? "同一对话 · 第二轮编辑结果" : "小艺返回预览"],
  ]) {
    $(key).alt = label;
    $(key + "Figure").querySelector("figcaption").textContent = label;
  }
  hide("pair", !before && !after);
  hide("beforeFigure", !before);
  hide("afterFigure", !after);
  const images = [];
  for (const [id, yes, path] of [
    ["before", before, chained ? "generated.png" : "input.png"],
    ["after", after, "result.png"],
  ]) {
    if ($(id).dataset.file !== base + path) hide(id);
    if (yes)
      images.push(
        picture(id, base + path, v).catch(() => {
          if (v === view) hide(id + "Figure");
        }),
      );
  }
  await Promise.all(images);
}
function describeInputs(inputs) {
  return inputs.map((v, i) => (inputs.length > 1 ? "第 " + (i + 1) + " 轮　" + v : v)).join("\n");
}
function lockInputs(inputs, demo = null) {
  previewTicket = null;
  previewStale = false;
  loadedDemo = demo;
  $("linkedRecording").replaceChildren();
  if (demo) $("linkedRecording").append(demoDetails(demo));
  lockedInputs = inputs?.length ? inputs : null;
  hide("fixedPanel", !lockedInputs && !demo);
  $("sample").options[0] &&
    ($("sample").options[0].textContent = needsDemoPhoto(demo)
      ? "请选择专用样图"
      : state.samples?.length === 1
        ? "需要图片时使用唯一测试图"
        : "未选择样图");
  txt("lockedText", describeInputs(lockedInputs || []));
  hide("plan");
}
function recordedInputs(j) {
  if (j.plan?.conditional) return null;
  if (j.inputs) return j.inputs;
  if (!j.turns?.length || j.plan?.turns !== j.turns.length || j.turns.some((t) => !("wait" in t)))
    return null;
  return j.turns.map((t) => t.prompt);
}
function asCase(j) {
  const data = { task: j.task };
  if (j.inputs) data.inputs = j.inputs;
  if (j.demonstration) data.demonstration = j.demonstration;
  if ((j.plan?.uses_image || (!j.plan?.steps && j.metrics)) && j.sample) {
    data.sample = j.sample;
    data.auto_import = !!j.auto_import;
  }
  if (j.visual_requested) data.visual = true;
  return data;
}
function fromEditor() {
  const task = $("task").value.trim();
  if (!task) throw Error("请先写下测试目标。");
  const data = { task };
  if (lockedInputs) data.inputs = lockedInputs;
  if (loadedDemo) data.demonstration = loadedDemo;
  if ($("sample").value) {
    data.sample = $("sample").value;
    data.auto_import = $("import").checked;
  }
  if ($("visual").checked) data.visual = true;
  return data;
}
async function loadCase(c) {
  if (active || queueId || queueBusy) throw Error("请等待当前测试完成。");
  $("task").value = c.task;
  lockInputs(c.inputs, c.demonstration);
  if (c.demonstration) {
    $("eraseChat").checked = $("resetCtx").checked = false;
    updatePrep();
  }
  $("import").checked = !!c.auto_import;
  if (c.sample && !state.samples.includes(c.sample)) {
    await settings(c.sample);
    if (!state.samples.includes(c.sample)) throw Error("此用例的样图未在本地找到，请先添加对应图片。");
  }
  $("sample").value = c.sample || "";
  await mediaChanged();
  mediaOpen(!!c.sample || needsDemoPhoto(c.demonstration));
  $("visual").checked = !!(c.visual && state.vision);
  $("task").focus();
  $("task").scrollIntoView({ block: "center", behavior: "smooth" });
  busy();
  if (c.visual && !state.vision) throw Error("此用例需要支持图片输入的模型，请先通过模型与 API 配置。");
}
function saveDialog(data, suggestions = null) {
  saving = data;
  candidateInputs = data.inputs || suggestions;
  hide("pinChoice", !candidateInputs);
  $("pin").checked = !!candidateInputs;
  txt("pinText", describeInputs(candidateInputs || []));
  txt("caseError", "");
  txt("caseText", data.task);
  $("caseName").value = data.name || data.task.slice(0, 36);
  $("caseModal").showModal();
  $("caseName").select();
}
async function list(pick = false) {
  const rev = ++goalTab;
  const showCases = tab === "cases";
  $("batchTab").setAttribute("aria-pressed", String(tab === "batches"));
  $("historyTab").setAttribute("aria-pressed", String(tab === "history"));
  $("caseTab").setAttribute("aria-pressed", String(showCases));
  hide("caseTools", !showCases);
  const rows = await api(tab === "batches" ? "batches" : showCases ? "cases" : "runs/recent");
  if (rev !== goalTab) return;
  if (tab === "batches") {
    renderBatchList($("list"), rows);
    listChanged();
    return;
  }
  const box = $("list");
  box.replaceChildren();
  if (!rows.length)
    box.append(el("p", "empty", showCases ? "保存一句话，留给下一次回归。" : "还没有运行记录。"));
  for (const j of rows) {
    if (showCases) {
      const row = el("div", "caseItem"),
        tools = el("div", "line");
      row.append(el("p", "clamp", j.name), el("small", "", j.task));
      if (j.demonstration) row.append(demoDetails(j.demonstration));
      if (j.inputs) {
        const details = el("details", "fixtureDetails");
        details.append(
          el("summary", "", "固定输入 · " + j.inputs.length + " 轮"),
          el("small", "fixed-text", describeInputs(j.inputs)),
        );
        row.append(details);
      }
      if (j.sample || j.visual)
        row.append(el("small", "", [j.sample, j.visual ? "启用视觉验收" : null].filter(Boolean).join(" · ")));
      for (const [title, fn] of [
        ["载入", () => loadCase(j)],
        ["运行", () => launch(j)],
        [
          "导出",
          () => {
            const { id, ...data } = j;
            download(
              new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }),
              "case-" + id + ".json",
            );
          },
        ],
      ]) {
        const b = el("button", "link", title);
        bind(b, fn);
        tools.append(b);
      }
      row.append(tools);
      box.append(row);
      continue;
    }
    const row = el("button", "record" + (current?.id === j.id ? " active" : ""));
    row.dataset.id = j.id;
    row.title = j.task;
    const line = el("span", "row"),
      pill = el("span");
    badge(pill, j.status);
    line.append(
      el(
        "small",
        "",
        j.created.slice(5, 16).replace("T", " ") + (j.timing?.总计 ? " · " + j.timing.总计 + " s" : ""),
      ),
      pill,
    );
    row.append(el("span", "clamp", j.task), line);
    bind(row, () => loadReport(j.id));
    box.append(row);
  }
  listChanged();
  if (pick && rows.length && !showCases && !new URLSearchParams(location.search).has("run"))
    await loadReport(rows[0].id);
}
async function follow(id) {
  clearTimeout(timer);
  try {
    const j = await api("runs/" + id);
    await show(j);
    if (j.status !== "running") {
      active = null;
      busy();
      await list();
      return;
    }
  } catch (e) {
    toast(e.message);
  }
  timer = setTimeout(() => follow(id), 600);
}
async function launch(c) {
  if (pendingReceipt) throw Error("上次请求尚未确认，请先查找运行记录。");
  if (!c?.id && previewStale) throw Error("请重新预览。");
  if (!connected || active || queueId || queueBusy || starting || planning)
    throw Error("请确认手机已连接且没有其他任务。");
  if (!state.text_configured) throw Error("请先在「模型与 API」中配置模型。");
  if (c?.id) await loadCase(c);
  if (needsDemoPhoto(loadedDemo) && !$("sample").value)
    throw Error("已载入用例。请明确选择专用样图后再运行。");
  if (loadedDemo?.uncertain?.length) throw Error("录屏存在待确认的步骤，请先核对。");
  if (active || queueId || queueBusy || starting) throw Error("请等待当前任务完成。");
  starting = true;
  busy();
  try {
    const session = confirmPrep($("resetCtx").checked, $("eraseChat").checked, 1);
    if (!session) return;
    const options = { execute: true, request_id: crypto.randomUUID(), ...session };
    const path = c?.id ? "cases/" + c.id + "/run" : "runs";
    const body = c?.id
      ? options
      : { ...fromEditor(), ...options, ...(previewTicket ? { plan_id: previewTicket } : {}) };
    const r = await startOnce(path, body);
    if (!r) return;
    active = r.id;
    previewTicket = null;
    hide("plan");
    $("eraseChat").checked = false;
    updatePrep();
    tab = "history";
    await list().catch((e) => toast(e.message));
    await follow(active);
  } finally {
    starting = false;
    busy();
  }
}
bind("historyTab", () => {
  tab = "history";
  return list();
});
bind("caseTab", () => {
  tab = "cases";
  return list();
});
bind("refresh", () => list(true));
bind("settings", () => {
  openModels();
});
bind("close", () => closeModels());
bind("media", () => mediaOpen($("mediaPanel").hidden));
bind("upload", () => $("file").click());
$("file").onchange = async () => {
  try {
    const file = $("file").files[0];
    if (!file) return;
    const r = await api("samples", file);
    await settings(r.sample);
    $("import").checked = true;
    toast("已加入本地样图库，任务需要图片时将导入手机。");
  } catch (e) {
    toast(e.message);
  } finally {
    $("file").value = "";
  }
};
$("sample").onchange = () => mediaChanged().catch((e) => toast(e.message));
for (const b of document.querySelectorAll("[data-example]"))
  bind(b, () => chooseExample(Number(b.dataset.example)));
bind("unpin", () => {
  lockInputs(null);
  busy();
});
$("task").oninput = () => {
  if (lockedInputs) toast("已修改目标，解除固定输入。");
  lockInputs(null);
  busy();
};
$("task").onkeydown = (e) => {
  if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && !e.isComposing && !$("run").disabled) {
    e.preventDefault();
    $("run").click();
  }
};
bind("preview", async () => {
  const { task, inputs, demonstration } = fromEditor();
  planning = true;
  previewStale = previewStale || !!previewTicket;
  previewTicket = null;
  busy();
  hide("plan", false);
  txt("plan", "正在解析测试目标…");
  try {
    const description = await api("plan/usage", { task, inputs, demonstration });
    if (
      $("task").value.trim() === task &&
      (inputs || null) === lockedInputs &&
      (demonstration || null) === loadedDemo
    ) {
      renderPreview(description);
      if (description.plan.uses_image) mediaOpen(true);
    }
  } catch (e) {
    if ($("task").value.trim() === task) txt("plan", e.message);
  } finally {
    planning = false;
    busy();
  }
});
bind("run", () => launch());
bind("stop", async () => {
  if (active) await api("runs/" + active + "/stop", {});
  toast("已请求停止，已发出的指令无法撤回。");
});
bind("download", async () => {
  const id = current.id;
  download(await api("runs/" + id + "/report.html", undefined, true), "一句测-" + id + ".html");
});
bind("reuse", () => loadCase(asCase(current)));
bind("saveCase", () => saveDialog(fromEditor()));
bind("keep", () => saveDialog(asCase(current), recordedInputs(current)));
bind("closeCase", () => $("caseModal").close());
bind("confirmCase", async () => {
  const name = $("caseName").value.trim();
  if (!name) {
    $("caseName").focus();
    return;
  }
  try {
    const data = { ...saving, name };
    if (candidateInputs && $("pin").checked) data.inputs = candidateInputs;
    else if (candidateInputs) {
      delete data.inputs;
      delete data.demonstration;
    }
    await api("cases", data);
    $("caseModal").close();
    tab = "cases";
    await list();
    toast("已保存用例，可直接复跑或导出 JSON。");
  } catch (e) {
    txt("caseError", e.message);
  }
});
bind("importCase", () => $("casefile").click());
$("casefile").onchange = async () => {
  try {
    const file = $("casefile").files[0];
    if (!file) return;
    if (file.size > 30000) throw Error("用例文件过大。");
    await api("cases", JSON.parse(await file.text()));
    await list();
    toast("已导入用例。");
  } catch (e) {
    toast(e.message);
  } finally {
    $("casefile").value = "";
  }
};
txt("local", "本地接口　" + location.origin + "/v1/runs");
async function startApp() {
  busy();
  await Promise.all([settings(), device(), list(true)]);
  if (queueId) followBatch(queueId);
  else if (active) follow(active);
  else await openWorkbenchLink();
  if (pendingReceipt) await restoreRequest();
  busy();
  setInterval(async () => {
    if (active || starting || queueId || queueBusy) return;
    await device();
    try {
      const s = await api("state");
      if (
        !starting &&
        !planning &&
        !queueBusy &&
        !s.active &&
        !s.batch &&
        !document.querySelector("dialog[open]") &&
        (s.planner !== state.planner ||
          s.text_configured !== state.text_configured ||
          s.vision !== state.vision ||
          s.text_provider !== state.text_provider)
      )
        await settings();
      if (s.batch && !queueId && !active && !starting) {
        queueId = s.batch;
        busy();
        followBatch(queueId);
        return;
      }
      if (s.active && !s.batch && !active && !queueId && !starting) {
        active = s.active;
        busy();
        follow(active);
      }
    } catch {}
  }, 5500);
}
