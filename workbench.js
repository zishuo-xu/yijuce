"use strict";

// This file controls presentation only. The executor still validates the plan, budget and evidence.
const narrow = matchMedia("(max-width: 820px)");
let previewTicket = null,
  previewStale = false,
  pendingReceipt = null,
  loadingReport = 0;
const pendingKey = "yijuce.pending";
try {
  const stored = sessionStorage.getItem(pendingKey);
  if (/^[0-9a-f-]{36}$/.test(stored)) pendingReceipt = stored;
} catch {}
function rememberRequest(id) {
  pendingReceipt = id;
  try {
    if (id) sessionStorage.setItem(pendingKey, id);
    else sessionStorage.removeItem(pendingKey);
  } catch {}
}
function invalidatePreview() {
  if (!previewTicket) return;
  previewStale = true;
  previewTicket = null;
  txt("plan", "模型配置已改变，请重新预览。");
  busy();
}
async function loadReport(id) {
  const token = ++loadingReport,
    version = view;
  const j = await api("runs/" + id);
  if (token !== loadingReport || version !== view) return;
  return show(j);
}
async function findRequest(id) {
  try {
    const receipt = await api("receipts/" + id);
    if (receipt.found === true && /^\d{8}-\d{6}-[0-9a-f]{8}$/.test(receipt.run_id))
      return { id: receipt.run_id };
  } catch {}
  return null;
}
async function startOnce(path, body) {
  rememberRequest(body.request_id);
  try {
    const r = await api(path, body);
    if (!/^\d{8}-\d{6}-[0-9a-f]{8}$/.test(r.id)) throw Error("缺少任务编号。");
    rememberRequest(null);
    return r;
  } catch (e) {
    if ([400, 401, 403, 404, 409].includes(e.http)) {
      rememberRequest(null);
      throw e;
    }
    for (let i = 0; i < 3; i++) {
      if (i) await new Promise((r) => setTimeout(r, 350 * i));
      const r = await findRequest(body.request_id);
      if (r) {
        rememberRequest(null);
        toast("已找到本次运行，继续查看结果。");
        return r;
      }
    }
    return null;
  }
}
async function restoreRequest() {
  const id = pendingReceipt;
  if (!id || starting) return;
  const r = await findRequest(id);
  if (id !== pendingReceipt) return;
  if (!r) {
    busy();
    return;
  }
  rememberRequest(null);
  $("eraseChat").checked = false;
  updatePrep();
  previewTicket = null;
  hide("plan");
  if (!active && !queueId) {
    active = r.id;
    busy();
    await follow(r.id);
  }
  busy();
}
let drawerOpen = false,
  rememberedDraft = "",
  lastTab;
function drawer(open, returnFocus = false) {
  drawerOpen = narrow.matches && open;
  $("sidebar").classList.toggle("opened", drawerOpen);
  $("sidebar").inert = narrow.matches && !drawerOpen;
  $("desk").inert = drawerOpen;
  $("openSidebar").setAttribute("aria-expanded", String(drawerOpen));
  hide("shade", !drawerOpen);
  document.body.classList.toggle("drawerOpen", drawerOpen);
  if (drawerOpen) $("closeSidebar").focus();
  else if (returnFocus && narrow.matches) $("openSidebar").focus();
}
function renderPreview(description) {
  const { plan, checks, messages, effects, model_usage, plan_id } = description;
  if (!plan_id || !effects || !checks || !messages) throw Error("预览缺少计划编号，请更新本地工作台。");
  const box = $("plan");
  const title = el("div", "row planHead");
  const costs = [(plan.conditional ? "最多 " : "") + effects.sends + " 次发送", effects.images + " 次出图"];
  if (effects.attachment) costs.push("需要样图");
  if (effects.app_switch) costs.push("切换应用");
  if (effects.screen_read) costs.push("本机识屏");
  if (effects.navigation) costs.push("动态查找");
  if (Number.isInteger(model_usage?.calls))
    costs.push(model_usage.calls ? "规划请求 " + model_usage.calls + " 次" : "规划未新增模型请求");
  title.append(
    el("b", "", "执行预览"),
    el("span", effects.images ? "creditNote" : "meta", costs.join(" · ")),
  );
  box.replaceChildren(title);
  if (plan.panel)
    box.append(el("div", "creditNote", "粘贴后会自动翻译，计入一次发送。工具会覆盖手机剪贴板，核对译文后返回，不切换语言。"));
  if (effects.images)
    box.append(
      el(
        "div",
        "creditNote",
        "出图可能消耗积分。" + (effects.continuation ? "第二轮直接发文字，不另选图片。" : ""),
      ),
    );
  let turn = 0;
  for (const [op, ...args] of plan.steps) {
    let label, details;
    if (op === "type") {
      label = plan.panel ? "粘贴一次" : plan.turns > 1 ? "第 " + ++turn + " 轮" : "发送";
      details = args[0];
    } else if (op === "choose") {
      label = "条件追问";
      details = conditionText(args);
    } else if (op === "verify") {
      label = "验收";
      details = [modes[args[0]] || args[0], args[1]].filter(Boolean).join(" · ");
    } else if (
      ["seek", "inspect", "visible", "absent", "tap", "back", "swipe", "agent", "field", "attach"].includes(op)
    ) {
      label = "操作";
      details = [ops[op], ...args].filter(Boolean).join(" · ");
    } else continue;
    const row = el("div", "previewLine");
    row.append(el("b", "", label), el("span", "", details));
    box.append(row);
  }
  const full = el("details", "planDetail"),
    actions = el("div");
  showPlan(actions, plan);
  full.append(
    el("summary", "", "查看 " + plan.steps.length + " 个步骤和模型用量"),
    actions,
    el("small", "studioNote", usageLine(model_usage) || "已在本机完成规划，本次没有新增模型请求。"),
  );
  box.append(full);
  previewTicket = plan_id;
  previewStale = false;
}
function setupView() {
  const available = state.text_configured === true;
  const needsModel = state.text_configured === false;
  const locked = active || starting || queueId || queueBusy || planning;
  hide("receiptHint", !pendingReceipt || starting);
  hide("result", !current && (!state.planner || (connected && available)));
  for (const [what, ok] of [
    ["phone", connected],
    ["model", available],
  ]) {
    $("" + what + "Stamp").classList.toggle("ready", !!ok);
    txt(what + "Stamp", ok ? "✓" : what === "phone" ? "1" : "2");
  }
  txt(
    "phoneStep",
    connected ? "HDC 已连接。解锁手机并打开小艺对话。" : "用 USB 或远程调试连接 HDC，确认手机已授权。",
  );
  txt("modelStep", available ? "已选择 " + state.planner + "。" : "点「测试连接」核对任务规划和识图能力。");
  txt("guideModel", available ? "检查模型" : "配置模型");
  $("guideModel").disabled = !!locked;

  const limited = needsDemoPhoto(loadedDemo) && !$("sample").value;
  const block = !!loadedDemo?.uncertain?.length;
  const empty = !$("task").value.trim();
  const warning = $("eraseChat").checked;
  const clear = $("resetCtx").checked;
  const runningText = active
    ? "正在操作手机，完成前请保持解锁。"
    : queueId || queueBusy
      ? "批次正在运行，可在侧栏查看进度。"
      : planning
        ? "正在生成计划，不会操作手机。"
        : starting
          ? "正在启动测试…"
          : "";
  let hint = runningText;
  if (!hint) {
    if (pendingReceipt) hint = "上次请求尚未确认，请先核对记录。";
    else if (previewStale) hint = "请先重新预览，再按确认的计划运行。";
    else if (!state.planner) hint = "正在检查本地服务…";
    else if (block) hint = "录屏里有待确认的步骤，请先核对。";
    else if (limited) hint = "这条用例需要你选择专用测试图。";
    else if (warning) hint = "已勾选删除记录，执行前需要再次确认。";
    else if (needsModel && !connected) hint = "真机测试还需连接手机、配置模型。";
    else if (needsModel) hint = "配置模型后，即可预览或运行。";
    else if (!connected) hint = "可以先预览计划。运行测试需要连接一台手机。";
    else if (empty) hint = "写下要小艺做什么，以及怎样算通过。";
    else hint = "预览不会操作手机。运行可能改写剪贴板，出图可能扣积分。";
  }
  if ($("actionHint").textContent !== hint) txt("actionHint", hint);
  $("actionHint").classList.toggle("warning", warning || block);
  hide(
    "setupAction",
    !!locked || (!needsModel && connected && !limited) || !state.planner || block || warning,
  );
  txt(
    "setupLabel",
    limited
      ? "选择样图"
      : needsModel && connected
        ? "配置模型"
        : !connected && available
          ? "连接方法"
          : "开始准备",
  );
  hide("shortcut", $("run").disabled || !$("setupAction").hidden);
  txt("prepChoice", warning ? "删除记录" : clear ? "清除上下文" : "沿用对话");
  $("prepToggle").classList.toggle("caution", warning);
  $("prepToggle").title = $("prepNote").textContent;
  $("preview").textContent = planning ? "正在预览…" : "预览计划";
  txt("runLabel", starting ? "启动中…" : previewTicket ? "按计划运行" : "运行测试");
  $("newTest").disabled = $("restartDraft").disabled = !!locked;
  $("tryTranslation").disabled = !!locked;
  $("setupModel").disabled = !!locked;
  $("checkAgain").disabled = !!locked;
  $("modelInfo").className = "badge " + (available ? "pass" : "");
  txt("modelInfo", available ? "已配置" : needsModel ? "待配置" : "检查中");
  $("phoneInfo").className = "badge " + (connected ? "pass" : "");
  txt("phoneInfo", connected ? "HDC 已连接" : "未连接");
  txt("connectDetail", connected ? "已检测到一台设备。" : $("device").title || "请检查 HDC 和手机授权。");
  $("connect").title = $("connectDetail").textContent;
  $("run").title = $("run").disabled ? hint : "运行测试 · ⌘ Enter";
  $("configIntro").textContent = needsModel
    ? "没有检测到 OpenCode Go 凭据。可以先登录 Go，或选择自定义 API。"
    : state.model_shared === false
      ? "当前沿用旧版分项配置。测试连接只验证所选模型。选择并应用新模型后，文字和图片共用它。"
      : "一个多模态模型即可生成计划、选择下一步并核对文字和图片。";
}
function filterSidebar() {
  const q = $("filterRecords").value.trim().toLocaleLowerCase();
  const entries = $("list").querySelectorAll(":scope > .record, :scope > .caseItem");
  let n = 0;
  for (const row of entries) {
    row.hidden = !!q && !(row.textContent + " " + row.title).toLocaleLowerCase().includes(q);
    if (!row.hidden) n++;
  }
  hide("nothingFound", !q || n > 0 || !entries.length);
  if (q) $("list").scrollTop = 0;
}
function listChanged() {
  if (lastTab !== tab) {
    $("filterRecords").value = "";
    $("list").scrollTop = 0;
    lastTab = tab;
  }
  $("filterRecords").placeholder = {
    history: "搜索记录",
    cases: "搜索用例",
    batches: "搜索批次",
  }[tab];
  hide("searchLine", !$("list").querySelector(".record,.caseItem"));
  filterSidebar();
}
function toggleExamples(open) {
  hide("morePrompts", !open);
  $("expandExamples").setAttribute("aria-expanded", String(open));
}
function chooseExample(n) {
  const last = $("task").value;
  if (last.trim() && last !== examples[n] && !lockedInputs && !loadedDemo) {
    rememberedDraft = last;
    hide("restartDraft", false);
  }
  $("task").value = examples[n];
  lockInputs(null);
  toggleExamples(false);
  if (n === 1) mediaOpen(true);
  $("task").focus();
  busy();
}
function showGuide() {
  setupView();
  if (!$("howto").open) $("howto").showModal();
}
function initWorkbench() {
  drawer(false);
  narrow.addEventListener("change", () => drawer(false));
  bind("openSidebar", () => drawer(true));
  bind("shade", () => drawer(false, true));
  bind("closeSidebar", () => drawer(false, true));
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && drawerOpen && !document.querySelector("dialog[open]")) drawer(false, true);
  });
  $("sidebar").addEventListener("click", (e) => {
    if (
      !drawerOpen ||
      !e.target.closest(".shortcuts button, .sideBottom button, #list .record, #list .caseItem button")
    )
      return;
    drawer(false, true);
  });
  $("filterRecords").addEventListener("input", filterSidebar);
  bind("checkReceipt", async () => {
    $("checkReceipt").disabled = true;
    try {
      await restoreRequest();
      if (pendingReceipt) toast("暂未取得回执，请核对手机。没有再次发起请求。");
    } finally {
      $("checkReceipt").disabled = false;
    }
  });
  bind("forgetReceipt", () => {
    rememberRequest(null);
    $("eraseChat").checked = false;
    updatePrep();
    busy();
  });
  bind("inspectRun", () => {
    $("revisit").open = true;
    $("revisit").scrollIntoView({ block: "center" });
    $("reviewText").focus();
  });
  bind("guidePhone", showGuide);
  bind("guideModel", openModels);
  bind("guide", showGuide);
  bind("connect", showGuide);
  bind("howClose", () => $("howto").close());
  bind("setupModel", () => {
    $("howto").close();
    openModels();
  });
  bind("setupAction", () => {
    if (needsDemoPhoto(loadedDemo) && !$("sample").value) {
      mediaOpen(true);
      $("sample").focus();
    } else if (connected && state.text_configured === false) openModels();
    else showGuide();
  });
  bind("checkAgain", async () => {
    $("checkAgain").disabled = true;
    txt("checkAgain", "正在检测…");
    try {
      await Promise.all([device(), settings()]);
    } finally {
      txt("checkAgain", "重新检测");
      busy();
    }
  });
  bind("tryTranslation", () => {
    $("howto").close();
    chooseExample(0);
  });
  bind("prepToggle", () => {
    const open = $("prepBar").hidden;
    hide("prepBar", !open);
    $("prepToggle").setAttribute("aria-expanded", String(open));
  });
  bind("expandExamples", () => toggleExamples($("morePrompts").hidden));
  bind("newTest", async () => {
    if ($("task").value.trim() && !lockedInputs && !loadedDemo) {
      rememberedDraft = $("task").value;
      hide("restartDraft", false);
    }
    $("task").value = "";
    lockInputs(null);
    $("resetCtx").checked = $("eraseChat").checked = $("visual").checked = $("import").checked = false;
    updatePrep();
    toggleExamples(false);
    mediaOpen(false);
    hide("prepBar");
    $("prepToggle").setAttribute("aria-expanded", "false");
    $("sample").value = "";
    current = null;
    view++;
    hide("content");
    hide("realHeading");
    hide("empty", false);
    for (const row of $("list").querySelectorAll(".active")) row.classList.remove("active");
    $("task").focus();
    scrollTo(0, 0);
    busy();
    await mediaChanged();
  });
  bind("restartDraft", () => {
    const text = $("task").value;
    $("task").value = rememberedDraft;
    rememberedDraft = text;
    hide("restartDraft", !text.trim());
    $("task").dispatchEvent(new Event("input"));
    $("task").focus();
  });
}
initWorkbench();
startApp().catch((e) => {
  txt("actionHint", "本地服务无法连接，请重新启动测试台后刷新。");
  toast(e.message);
});
