"use strict";
// A demonstration provides input fixtures and independent checks, never permission to run.
let loadedDemo = null;
const needsDemoPhoto = (d) => !!d?.observations?.some((o) => o.kind === "attachment");
const timeLabel = (ms) =>
  String(Math.floor(ms / 60000)).padStart(2, "0") + ":" + ((ms % 60000) / 1000).toFixed(1).padStart(4, "0");
const demoLabels = {
  screen: "界面",
  input: "输入",
  attachment: "选图",
  reply: "示范回复",
  image: "示范结果",
  foreground: "前台",
  return: "返回",
  unclear: "待确认",
};
function demoTimeline(d) {
  const body = el("div", "timelineBody");
  if (d.uncertain?.length) body.append(el("p", "warning", "待确认 · " + d.uncertain.join("　")));
  const list = el("ol", "timeline");
  for (const o of d.observations) {
    const li = el("li");
    li.append(
      el("time", "", timeLabel(o.ms)),
      el("b", "", demoLabels[o.kind] || o.kind),
      el("span", "", o.text),
    );
    list.append(li);
  }
  body.append(list, el("h3", "", "复现时的验收要求"));
  const checks = el("ol", "criteria");
  for (const c of d.checks) checks.append(el("li", "", c.criterion));
  body.append(checks, el("small", "", "示范回复仅作记录。运行时会重新核对本次结果。"));
  if (needsDemoPhoto(d))
    body.append(el("p", "sampleNotice", "这段示范有选图操作，运行前请指定本次的测试样图。"));
  return body;
}
function demoDetails(d) {
  const details = el("details", "demoDetails");
  details.append(
    el(
      "summary",
      "",
      (d.synthetic ? "模拟录屏" : "录屏") +
        " · " +
        d.source +
        "　" +
        timeLabel(d.start_ms) +
        " – " +
        timeLabel(d.end_ms),
    ),
    demoTimeline(d),
  );
  return details;
}
function renderEvidence(j) {
  const observed = $("observedWindow"),
    source = $("sourceDemo");
  observed.replaceChildren();
  source.replaceChildren();
  for (const t of j.turns || []) {
    if (t.foreground) {
      const w = t.foreground,
        group = el("details", "demoDetails evidence"),
        line = el("div", "focusStrip");
      let last;
      for (const [ms, name] of w.samples) {
        if (last !== name) line.append(el("span", "", name + "　+" + (ms / 1000).toFixed(2) + " s"));
        last = name;
      }
      group.append(
        el("summary", "", "系统焦点 · " + w.before + " → " + w.target + "　" + w.samples.length + " 次采样"),
        line,
      );
      if (w.active)
        group.append(
          el("small", "", "交互窗口复核　" + w.active[1] + " · +" + (w.active[0] / 1000).toFixed(2) + " s"),
        );
      if (j.recovery) group.append(el("p", "", j.recovery.reason));
      observed.append(group);
    }
  }
  if (j.resumption) observed.append(el("p", "resumeWarning", j.note));
  if (j.demonstration) source.append(demoDetails(j.demonstration));
}
function openModels(video = false) {
  $("textMode").value = $("visionMode").value = $("decisionMode").value = "keep";
  $("decisionMode").onchange();
  $("clipConfig").open = video;
  hide("textFields");
  hide("visionFields");
  hide("modelResult");
  txt("configMsg", "");
  if (!$("dialog").open) $("dialog").showModal();
  if (video) $("clipUrl").focus();
}
function configureModels() {
  const val = (k) => $(k).value.trim();
  function config(prefix) {
    const video = prefix === "clip";
    const url = val(prefix + (video ? "Url" : "url")),
      model = val(prefix + (video ? "Model" : "model")),
      key = val(prefix + (video ? "Key" : "key"));
    if (!url || !model) throw Error("请输入接口地址和模型 ID。");
    return { url, model, key };
  }
  function planner() {
    const mode = val("textMode");
    if (mode === "keep") return {};
    return {
      planner:
        mode === "custom"
          ? config("p")
          : mode === "mlx"
            ? { provider: "mlx" }
            : { provider: "opencode-go", model: mode },
    };
  }
  const guarded = (id, fn) =>
    bind(id, async () => {
      $(id).disabled = true;
      txt("configMsg", "");
      try {
        await fn();
      } catch (e) {
        txt("configMsg", e.message);
      } finally {
        $(id).disabled = id === "clipOff" ? !state.video : false;
      }
    });
  $("decisionMode").onchange = () => {
    const choice = val("decisionMode");
    const [provider, scope] = choice.split(":");
    const where = provider === "typesafe" ? "TypeSafe 直连，使用独立密钥" : "OpenCode Go，使用订阅凭据";
    const detail = scope === "route"
      ? "Jev 仅接收导航目标、候选名称和页面状态。答复由文字模型和本机规则核验。"
      : "Jev 参与选路和短答验收，可接收本次任务和答复。低置信度交给文字模型。";
    txt("decisionNote", choice === "keep"
      ? "切换文字模型时会关闭旧的混合配置。可同时重新选择 Jev 通道。"
      : choice === "planner" ? "动态选路和语义验收都使用文字模型。"
      : where + "。保存会发送一个公开样例。" + detail + "不向 Jev 传截图。");
  };
  $("textMode").onchange = () => {
    hide("textFields", val("textMode") !== "custom");
    hide("modelResult");
  };
  $("visionMode").onchange = () => hide("visionFields", val("visionMode") !== "custom");
  $("dialog").addEventListener("close", () => {
    for (const k of ["pkey", "vkey", "clipKey"]) $(k).value = "";
  });
  $("textFields").oninput = () => hide("modelResult");
  guarded("testModel", async () => {
    const cfg = planner();
    hide("modelResult", false);
    txt("modelResult", "正在核对规划、正确结果和错误结果…");
    $("save").disabled = $("textMode").disabled = true;
    try {
      const x = await api("check-model", cfg),
        box = $("modelResult");
      box.replaceChildren(
        el("b", "", x.model + " · " + (x.ok ? "验证通过" : "请检查配置") + " · " + x.seconds + " s"),
      );
      for (const row of x.items)
        box.append(
          el(
            "div",
            row.ok ? "" : "warning",
            (row.ok ? "通过" : "未通过") + "　" + row.name + (row.reason ? " · " + row.reason : ""),
          ),
        );
    } catch (e) {
      hide("modelResult");
      throw e;
    } finally {
      $("textMode").disabled = $("save").disabled = false;
    }
  });
  guarded("save", async () => {
    const data = planner(),
      mode = val("visionMode");
    const d = val("decisionMode");
    if (d === "planner") data.decision = { mode: d };
    else if (d !== "keep") {
      const [provider, scope] = d.split(":");
      data.decision = { mode: "hybrid", provider, ...(scope ? { scope } : {}) };
    }
    if (mode !== "keep") data.vision = mode === "off" ? null : config("v");
    if (Object.keys(data).length) await api("config", data);
    $("dialog").close();
    await settings();
    hide("plan");
    toast(Object.keys(data).length ? "模型已更新。可先预览计划。" : "保持当前配置。");
  });
  async function clipChange(video) {
    await api("config/video", { video });
    $("clipKey").value = "";
    await settings();
    toast(video ? "已设置视频接口，发送视频前还会请你确认。" : "已关闭视频接口。");
    $("dialog").close();
  }
  guarded("clipSave", () => clipChange(config("clip")));
  guarded("clipOff", () => clipChange(null));
}
let openStudy;
function configureStudio() {
  let epoch = 0,
    collection = null,
    observation = null,
    selected = 0,
    pending = null;
  const warning = (s) => txt("studioAlert", s || "");
  const cancelClip = () => {
    pending = null;
    hide("sendClip");
    $("sourceVideo").value = "";
  };
  const start = () => {
    epoch++;
    collection = observation = null;
    selected = 0;
    cancelClip();
    hide("studioBody");
    warning("正在读取录屏用例…");
    return epoch;
  };
  function action(id, fn) {
    bind(id, async () => {
      const button = $(id);
      button.disabled = true;
      try {
        await fn();
      } catch (e) {
        if ($("studio").open) warning(e.message);
        else toast(e.message);
      } finally {
        button.disabled = false;
      }
    });
  }
  const live = (v) => v === epoch && $("studio").open;
  function showCase(i) {
    selected = i;
    const c = collection.cases[i],
      d = c.demonstration;
    Array.from($("clipList").children).forEach((b, n) => b.setAttribute("aria-pressed", String(i === n)));
    const box = $("clipDetail");
    box.replaceChildren(el("h3", "", c.name), el("p", "", c.task), demoTimeline(d));
    $("studyLoad").textContent = d.uncertain?.length ? "载入并核对" : "载入当前用例";
  }
  function render(suite, raw = null) {
    collection = suite;
    observation = raw;
    warning();
    hide("studioBody", false);
    const list = $("clipList");
    list.replaceChildren();
    txt("clipTitle", suite.name);
    txt(
      "clipFacts",
      suite.cases.length + " 条用例 · " + suite.max_sends + " 次发送 · " + suite.max_images + " 次出图",
    );
    hide("saveStudy", !raw);
    suite.cases.forEach((c, i) => {
      const d = c.demonstration,
        b = el("button", "clipOption");
      b.append(
        el(
          "small",
          "",
          (d.synthetic ? "模拟" : "录屏") + "　" + timeLabel(d.start_ms) + " – " + timeLabel(d.end_ms),
        ),
        el("b", "", c.name),
      );
      b.onclick = () => showCase(i);
      list.append(b);
    });
    showCase(0);
  }
  async function preview(raw, v) {
    if (!live(v)) return;
    const suite = await api("learn", { recording: raw });
    if (live(v)) render(suite, raw);
  }
  async function sample() {
    const v = start();
    await preview(await api("learn/example"), v);
  }
  async function libraryView(fallback = false) {
    const v = start(),
      rows = (await api("cases")).filter((c) => c.demonstration);
    if (!live(v)) return;
    if (!rows.length) {
      if (fallback) return sample();
      warning("还没有保存的录屏用例。可试用模拟示例或导入观察记录。");
      return;
    }
    const groups = new Map();
    for (const c of rows) {
      const key = c.demonstration.source;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(c);
    }
    const items = Array.from(groups.values())
      .flatMap((rows) => rows.sort((a, b) => a.demonstration.start_ms - b.demonstration.start_ms))
      .slice(0, 100);
    render({
      version: 1,
      name: groups.size === 1 ? items[0].demonstration.source : "已保存的录屏用例",
      cases: items,
      max_sends: items.reduce((n, c) => n + (c.inputs?.length || 0), 0),
      max_images: items.reduce(
        (n, c) => n + c.demonstration.checks.filter((q) => q.kind === "image").length,
        0,
      ),
    });
  }
  openStudy = async () => {
    if (!$("studio").open) $("studio").showModal();
    await libraryView(true);
  };
  action("study", openStudy);
  action("studioLibrary", () => libraryView());
  action("studioSample", sample);
  action("studioClose", () => $("studio").close());
  $("studio").addEventListener("close", () => {
    ++epoch;
    cancelClip();
  });
  action("studioImport", () => $("studyFile").click());
  $("studyFile").onchange = async () => {
    const file = $("studyFile").files[0];
    $("studyFile").value = "";
    if (!file) return;
    const v = start();
    try {
      if (file.size > 2000000) throw Error("请导入 2 MB 以内的观察记录。");
      const data = JSON.parse((await file.text()).replace(/^\uFEFF/, ""));
      if (data.cases) throw Error("这是测试集，请从「批量测试」导入。这里接受带时间戳的录屏观察记录。");
      await preview(data, v);
    } catch (e) {
      if (live(v)) warning(e.message);
    }
  };
  action("studioVideo", () => {
    if (!state.video) {
      $("studio").close();
      openModels(true);
      txt("configMsg", "请先配置能分析整段视频的独立模型。");
      return;
    }
    $("sourceVideo").click();
  });
  $("sourceVideo").onchange = () => {
    const file = $("sourceVideo").files[0];
    cancelClip();
    if (!file) return;
    if (!state.video || file.size < 32 || file.size > 20000000 || !/[.](mp4|webm)$/i.test(file.name)) {
      warning("请选择 20 MB 以内的 MP4 或 WebM。");
      return;
    }
    ++epoch;
    pending = { file, revision: state.video.revision };
    warning();
    txt("clipFile", file.name + " · " + (file.size / 1000000).toFixed(2) + " MB");
    txt(
      "clipDest",
      "将向 " +
        state.video.host +
        " 的 " +
        state.video.model +
        " 发送整段录屏，包括通知和音轨。请先确认画面不含隐私。",
    );
    hide("sendClip", false);
  };
  action("cancelClip", cancelClip);
  action("allowClip", async () => {
    if (!pending) return;
    const { file, revision } = pending,
      v = start();
    warning("正在分析整段录屏…");
    const r = await fetch("/v1/learn/video", {
      method: "POST",
      body: file,
      headers: {
        "X-XY-Client": "bench",
        "Content-Type": file.type || "application/octet-stream",
        "X-XY-Video-Consent": revision,
      },
    });
    const obj = await r.json();
    if (!live(v)) return;
    if (!r.ok) throw Error(obj.error || "视频接口没有返回观察记录。");
    await preview(obj, v);
  });
  action("saveStudy", async () => {
    const v = epoch;
    if (!observation) return;
    const data = await api("learn", { recording: observation, save: true });
    if (!live(v)) return;
    const idx = selected;
    render(data);
    showCase(idx);
    toast("已保存 " + data.cases.length + " 条录屏用例。");
    if (tab === "cases") await list();
  });
  const clean = () => ({ ...collection, cases: collection.cases.map(goalOnly) });
  action("studioExport", () =>
    download(
      new Blob([JSON.stringify(clean(), null, 2)], { type: "application/json" }),
      "recording-suite.json",
    ),
  );
  action("studyLoad", async () => {
    const c = collection.cases[selected];
    $("studio").close();
    await loadCase(c);
  });
  action("studyBatch", async () => {
    const data = clean();
    if (suiteRows().length && !confirm("带入录屏用例会替换当前批量编辑区，继续吗？")) return;
    $("studio").close();
    await editBatch(data);
    $("batchClear").checked = $("batchErase").checked = false;
    $("batchSample").value = "";
    changedBatch();
  });
}
async function openWorkbenchLink() {
  if (document.readyState === "loading")
    await new Promise((resolve) => document.addEventListener("DOMContentLoaded", resolve, { once: true }));
  const qs = new URLSearchParams(location.search),
    id = qs.get("case"),
    bid = qs.get("batch"),
    rid = qs.get("run");
  if (qs.get("learn") === "1") await openStudy();
  else if (/^\d{8}-\d{6}-[0-9a-f]{8}$/.test(bid)) {
    await viewBatch(bid);
    const base = qs.get("base");
    if (
      showingBatch?.id === bid && !$("queueCompare").hidden &&
      /^\d{8}-\d{6}-[0-9a-f]{8}$/.test(base) && base !== bid
    ) {
      try {
        await showComparison(base);
        if (showingBatch?.id === bid && $("batchModal").open && !$("comparePane").hidden)
          $("comparePane").scrollIntoView({block: "nearest"});
      } catch (e) {
        if (showingBatch?.id === bid) queueMessage(e.message);
      }
    }
  }
  else if (/^[a-f0-9]{18}$/.test(id)) await loadCase(await api("cases/" + id));
  else if (/^\d{8}-\d{6}-[0-9a-f]{8}$/.test(rid)) await show(await api("runs/" + rid));
}
document.addEventListener("DOMContentLoaded", () => {
  configureModels();
  configureStudio();
});
