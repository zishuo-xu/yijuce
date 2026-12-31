import datetime
import json
import os
import re
import threading
import time
import urllib.parse
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from copy import deepcopy
from functools import partial

import cloud
import conversation
import editor
import foreground
import grading
import imagechain
import jev
import localvision
import modelmeter
import navigator
import quality
import recheck
import recording
import screenreader
import sensing
import toolbar
from batches import BatchQueue
from cases import fixed_inputs
from device import ROOT, Driver
from reporting import render

SAMPLES = ROOT / "samples"
REPORTS = ROOT / "reports"


def default_sample():
    # Only a single local test asset is unambiguous. Never infer from the
    # first photo on the phone.
    if not SAMPLES.is_dir():
        return None
    files = [
        f.name
        for f in SAMPLES.iterdir()
        if f.is_file()
        and not f.is_symlink()
        and re.fullmatch(r"[A-Za-z0-9_-]{1,80}\.(?:png|jpg|jpeg)", f.name)
    ]
    return files[0] if len(files) == 1 else None


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def valid(name):
    if (
        not isinstance(name, str)
        or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}\.(?:png|jpg|jpeg)", name)
        or not (SAMPLES / name).is_file()
        or (SAMPLES / name).is_symlink()
    ):
        raise ValueError("没有找到唯一的测试样图，请在测试图片中添加并选择样图。")
    return name


def atomic(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    temp.replace(path)


def save_preview(im, path):
    x = im.copy()
    x.thumbnail((1280, 1280))
    x.save(path, format="PNG")


def report(j):
    f = REPORTS / j["id"]
    (f / "report.html").write_text(render(f, j))
    atomic(f / "run.json", j)


class Runner:
    def __init__(
        self,
        *,
        driver_factory=None,
        planner_fn=None,
        judge_fn=None,
        analyze_fn=None,
        decision_fn=None,
        app_name="小艺",
    ):
        if app_name != "小艺" and not (driver_factory and planner_fn):
            raise ValueError("扩展应用需提供设备适配器和对应的规划函数。")
        self.hybrid = None
        self.decision_fn = decision_fn or self.choose
        self.routes = navigator.Memory()
        self.app_name = app_name
        self.driver_factory = driver_factory or Driver
        self.planner_fn = planner_fn or cloud.plan
        self.judge_fn = judge_fn or self.assess
        self.analyze_fn = analyze_fn or quality.analyze
        self.lock = threading.RLock()
        self.active = None
        self.batches = BatchQueue(self, lambda: REPORTS)
        self.worker = None
        self.stop = threading.Event()
        self.cache = {}
        self.pending_plans = {}
        self.planner_revision = 0
        self.planner = self.env("PLAN")
        self.vision = self.env("VISION")
        self.video = self.env("VIDEO")
        self.video_revision = uuid.uuid4().hex

    def env(self, prefix):
        def v(key):
            return os.getenv("XY_" + prefix + "_" + key, "")

        if v("URL"):
            return cloud.adapter(v("URL"), v("MODEL"), v("KEY"))

    def use_local_vision(self, enabled):
        if type(enabled) is not bool:
            raise ValueError("本机视觉开关须为布尔值。")
        with self.lock:
            if self.active or self.batches.active:
                raise RuntimeError("请等待当前测试结束。")
            if self.vision and not self.vision.get("local_mlx"):
                raise RuntimeError("已有自定义视觉模型，请先在模型设置中关闭。")
            if enabled and not localvision.available():
                raise ValueError("尚未安装本机视觉模型。")
            self.vision = localvision.config() if enabled else None

    def config_video(self, data):
        with self.lock:
            if self.active or self.batches.active:
                raise RuntimeError("请等待当前任务结束。")
            if data is not None and (
                not isinstance(data, dict)
                or set(data) - {"url", "model", "key"}
                or not all(isinstance(data.get(k, ""), str) for k in ("url", "model", "key"))
            ):
                raise ValueError("视频模型参数格式错误。")
            video = (
                None
                if data is None
                else cloud.adapter(data.get("url", ""), data.get("model", ""), data.get("key", ""))
            )
            if video and video["url"] == cloud.GO:
                raise ValueError("请使用支持视频输入的独立 API。")
            self.video = video
            self.video_revision = uuid.uuid4().hex

    def video_input(self, clip, revision):
        with self.lock:
            if not self.video or not revision or revision != self.video_revision:
                raise ValueError("整段视频未获授权或视频模型已经变更，请重新确认目标服务。")
            dest = self.video
        return recording.analyze(clip, dest)

    @staticmethod
    def provider(data, *, text):
        if data is None:
            return None
        if not isinstance(data, dict):
            raise ValueError("模型参数格式错误。")
        if "provider" in data:
            if (
                text
                and data.get("provider") == "opencode-go"
                and set(data) == {"provider", "model"}
                and data["model"] in cloud.GO_MODELS
            ):
                return dict(provider="opencode-go", model=data["model"])
            if text and data == {"provider": "mlx"} and localvision.available():
                return dict(local_mlx=True, model="本机文字 · MLX")
            raise ValueError("模型选项不受支持，或本机模型未安装。")
        if set(data) - {"url", "model", "key"} or not all(
            isinstance(data.get(v, ""), str) for v in ("url", "model", "key")
        ):
            raise ValueError("模型参数格式错误。")
        return cloud.adapter(data.get("url", ""), data.get("model", ""), data.get("key", ""))

    def choose(self, payload):
        def primary(data):
            return cloud.ask(navigator.SYSTEM, data, self.planner)

        return self.hybrid.choose(payload, primary) if self.hybrid else primary(payload)

    def assess(self, *args):
        if self.hybrid and self.hybrid.scope == "all":
            return cloud.judge(*args, arbiter=self.hybrid)
        return cloud.judge(*args)

    def decision_state(self):
        return self.hybrid.describe() if self.hybrid else {"mode": "planner"}

    def decision_ready(self):
        if self.hybrid and self.hybrid.fault:
            raise RuntimeError(self.hybrid.fault)

    def config(self, body):
        with self.lock:
            if self.active or self.batches.active:
                raise RuntimeError("请等待当前任务结束。")
            if not isinstance(body, dict) or set(body) - {"planner", "vision", "decision"}:
                raise ValueError("请检查模型参数。")
            planner = self.provider(body["planner"], text=True) if "planner" in body else self.planner
            vision = self.provider(body["vision"], text=False) if "vision" in body else self.vision
            # Private/local planners cannot silently inherit a cloud decision layer.
            candidate = self.hybrid if planner == self.planner else None
            probe = modelmeter.Meter()
            if "decision" in body:
                mode = body["decision"]
                if mode == {"mode": "planner"}:
                    candidate = None
                elif (
                    isinstance(mode, dict)
                    and set(mode) in ({"mode", "provider"}, {"mode", "provider", "scope"})
                    and mode.get("mode") == "hybrid"
                ):
                    candidate = jev.Policy(mode["provider"], scope=mode.get("scope", "all"))
                    try:
                        probe.call("probe", candidate.probe)
                    except Exception:
                        candidate.close()
                        raise
                else:
                    raise ValueError("请明确选择决策模型及其通道。")
            if planner != self.planner:
                self.cache.clear()
                self.planner_revision += 1
            if planner != self.planner or candidate is not self.hybrid:
                self.routes.clear()
            if self.hybrid and candidate is not self.hybrid:
                self.hybrid.close()
            self.planner, self.vision, self.hybrid = planner, vision, candidate
            return probe.summary()

    def check_model(self, body):
        """Probe a candidate with public fixtures only, before changing any configuration."""
        if not isinstance(body, dict) or set(body) - {"planner"}:
            raise ValueError("模型自检只接受文字模型配置。")
        with self.lock:
            if self.active or self.batches.active:
                raise RuntimeError("请等待当前测试结束。")
            api = self.provider(body["planner"], text=True) if "planner" in body else self.planner
        name = api["model"] if api else cloud.MODEL
        if api and api.get("local_mlx"):
            with localvision.session(api) as local:
                return cloud.probe(local, name)
        return cloud.probe(api, name)

    def preview(self, task, inputs=None, demonstration=None):
        if not isinstance(task, str) or not 1 <= len(task.strip()) <= 1200:
            raise ValueError("请填写 1 至 1200 字的测试目标。")
        inputs = fixed_inputs(inputs)
        if demonstration is not None:
            demonstration = recording.normalize(demonstration, task, inputs)
            recording.ready(demonstration)
        key = (task, tuple(inputs or []))
        with self.lock:
            api = self.planner
            token = (self.planner_revision, key)
            cached = self.cache.get(key)
            if cached and time.monotonic() - cached[0] < 600:
                return recording.align(
                    cloud.validate(deepcopy(cached[1]), task, self.app_name), demonstration
                )
            shared = self.pending_plans.get(token)
            owner = shared is None
            if owner:
                shared = self.pending_plans[token] = Future()
        # Never wait with the task lock held. We share only plan generation,
        # not demonstration constraints, an observation or a physical action.
        if owner:
            try:
                kwargs = {"inputs": inputs.copy()} if inputs else {}
                raw = self.planner_fn(task, api, **kwargs)
                plan = cloud.validate(raw, task, self.app_name)
                if inputs and [step[1] for step in plan["steps"] if step[0] == "type"] != inputs:
                    raise ValueError("计划与固定输入不一致，已在操作手机前停止。请先预览计划。")
                with self.lock:
                    if token[0] == self.planner_revision:
                        if len(self.cache) >= 64 and key not in self.cache:
                            self.cache.pop(next(iter(self.cache)))
                        self.cache[key] = (time.monotonic(), deepcopy(plan))
                shared.set_result(plan)
            except BaseException as exc:
                shared.set_exception(exc)
                raise
            finally:
                with self.lock:
                    self.pending_plans.pop(token, None)
        result = cloud.validate(deepcopy(shared.result()), task, self.app_name)
        return recording.align(result, demonstration)

    def state(self):
        with self.lock:
            return dict(
                active=self.active,
                decision=self.decision_state(),
                batch=self.batches.active,
                app=self.app_name,
                planner=self.planner["model"] if self.planner else cloud.MODEL,
                local_planner_selected=bool(self.planner and self.planner.get("local_mlx")),
                text_provider=(
                    "opencode-go"
                    if not self.planner
                    else "mlx"
                    if self.planner.get("local_mlx")
                    else self.planner.get("provider", "custom")
                ),
                foreground_apps=list(foreground.APPS),
                navigation=dict(
                    enabled=self.app_name == "小艺",
                    max_actions=navigator.MAX_ACTIONS,
                    max_depth=navigator.MAX_DEPTH,
                    max_decisions=navigator.MAX_DECISIONS,
                    hints=len(self.routes.entries),
                ),
                video=dict(
                    host=urllib.parse.urlsplit(self.video["url"]).netloc,
                    model=self.video["model"],
                    revision=self.video_revision,
                )
                if self.video
                else None,
                vision=self.vision["model"] if self.vision else None,
                local_vision_available=localvision.available(),
                screen_reader=screenreader.available(),
                local_vision_selected=bool(self.vision and self.vision.get("local_mlx")),
                samples=[
                    p.name
                    for p in sorted(SAMPLES.glob("*"))
                    if re.fullmatch(r"[A-Za-z0-9_-]{1,80}\.(?:png|jpg|jpeg)", p.name)
                    and p.is_file()
                    and not p.is_symlink()
                ],
            )

    def start(self, body, *, owner=None, prepared=None, session=None, retain=False):
        with self.lock:
            if owner != self.batches.active:
                raise RuntimeError("手机正由批量测试占用。")
            preparation = conversation.options(body)
            inputs = fixed_inputs(body.get("inputs"))
            demo = body.get("demonstration")
            if demo is not None:
                if not isinstance(body.get("task"), str):
                    raise ValueError("录屏缺少测试目标。")
                demo = recording.normalize(demo, body["task"], inputs)
                recording.ready(demo)
            request_id = body.get("request_id")
            if request_id is not None:
                if not isinstance(request_id, str) or not re.fullmatch("[a-zA-Z0-9_-]{8,96}", request_id):
                    raise ValueError("request_id 需为 8 至 96 位字母、数字、下划线或连字符。")
                for path in REPORTS.glob("*/run.json"):
                    data = json.loads(path.read_text())
                    if data.get("request_id") == request_id:
                        if data.get("conversation", {}) != preparation or any(
                            data.get(k) != v
                            for k, v in [
                                ("task", body.get("task")),
                                ("inputs", inputs),
                                ("demonstration", demo),
                                ("sample", body.get("sample", data.get("sample"))),
                                ("visual_requested", body.get("visual") is True),
                                ("auto_import", body.get("auto_import") is True),
                            ]
                        ):
                            raise RuntimeError("请求编号已用于另一项测试。")
                        return data["id"]
            if self.active:
                raise RuntimeError("手机已有运行中的任务。")
            self.decision_ready()
            if demo and recording.needs_photo(demo):
                if not body.get("sample"):
                    raise ValueError("录屏选图用例需要明确选择本次专用样图。")
                valid(body["sample"])
            task = body.get("task")
            name = body.get("sample")
            if name is not None and not isinstance(name, str):
                raise ValueError("样图名称无效。")
            if not isinstance(task, str) or not 1 <= len(task.strip()) <= 1200:
                raise ValueError("请填写有效的测试任务。")
            if body.get("execute") is not True:
                raise ValueError("真机发送可能消耗积分，须明确传入 execute=true。")
            if body.get("visual") is True and not self.vision:
                raise ValueError("请先配置视觉模型。")
            if any(k in body and type(body[k]) is not bool for k in ("auto_import", "visual")):
                raise ValueError("测试选项须为布尔值。")
            for folder in (REPORTS, SAMPLES):
                folder.mkdir(exist_ok=True, parents=True, mode=0o700)
            rid = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8]
            (REPORTS / rid).mkdir()
            job = dict(
                id=rid,
                request_id=request_id,
                inputs=inputs,
                visual_requested=body.get("visual") is True,
                auto_import=body.get("auto_import") is True,
                created=now(),
                task=task,
                sample=name,
                model=self.state()["planner"],
                decision=self.decision_state(),
                app=self.app_name,
                batch=owner,
                conversation=preparation,
                preparation=[],
                events=[],
                status="running",
                timing={},
            )
            if demo:
                job["demonstration"] = demo
            atomic(REPORTS / rid / "run.json", job)
            self.active = rid
            self.stop.clear()
            self.worker = threading.Thread(
                target=self.run, args=(job, body, prepared, session, retain), name=f"test-{rid}"
            )
            self.worker.start()
            return rid

    def shutdown(self):
        with self.lock:
            self.stop.set()
            self.batches.stop.set()
            worker = self.batches.worker if self.batches.active else self.worker
        if worker and worker is not threading.current_thread():
            worker.join()
        if self.hybrid:
            self.hybrid.close()

    def cancel(self, rid):
        with self.lock:
            if self.active != rid:
                raise RuntimeError("任务不在执行。")
            self.stop.set()

    def run(self, j, body, prepared=None, session=None, retain=False):
        f = REPORTS / j["id"]
        clock = time.monotonic
        start = clock()
        timing = {}
        d = meter = None
        action_started = None
        usage = getattr(session, "current_meter", None) or modelmeter.Meter()
        reused = False
        j.update(turns=[], checks=[], trace=[])

        def check():
            if self.stop.is_set():
                raise InterruptedError("已停止后续操作，发出的请求无法撤回。")

        def log(msg):
            j["events"].append(f"+{clock() - start:.2f}s　{msg}")
            atomic(f / "run.json", j)

        def add(k, seconds):
            timing[k] = timing.get(k, 0) + seconds
            j["timing"][k] = round(timing[k], 2)

        def boot():
            nonlocal d, reused, meter
            check()
            d = self.driver_factory(log, check)
            if session is not None:
                reused = session.connect(d)
            else:
                d.connect()
            if d.link:
                meter = sensing.Meter(d)
                # A reused RPC session is already warm. Skip querying a text field
                # when the first real observation must be a complete layout.
                needs_layout = bool(prepared and prepared["steps"][1][0] not in ("type", "attach"))
                fast = getattr(d, "fast_observe", False) and prepared
                direct = bool(
                    fast
                    and prepared["steps"][1][0] == "type"
                    and (
                        not reused
                        or getattr(session, "field_offer", None)
                        or prepared.get("context_image")
                        or getattr(session, "next_ranking", None)
                        or (reused and sensing.slow_reads(d.link))
                    )
                )
                if direct:
                    # A complete layout can be cheaper than the idle barrier +
                    # a selector and two property fetches. Charge it to open.
                    d.launch_search = False
                elif fast and needs_layout:
                    d.launch_search = True
                else:
                    d.warmup()
            return round(clock() - start, 3)

        def plan():
            result = (
                recording.align(cloud.validate(prepared, j["task"], self.app_name), j.get("demonstration"))
                if prepared
                else usage.call("plan", self.preview, j["task"], j.get("inputs"), j.get("demonstration"))
            )
            return result, round(clock() - start, 3)

        def inspect_image(src, out, criterion, mode, turn):
            vision = self.vision if j.get("visual_requested") else None
            if vision:
                log("调用已配置的视觉模型")
            v, details = usage.call(
                "vision",
                recheck.image_check,
                src,
                out,
                criterion,
                mode,
                turn["prompt"],
                analyze=self.analyze_fn,
                vision=vision,
                chained=bool(turn.get("source_turn")),
            )
            j.update(details)
            if "metrics" in v:
                j["metrics"] = v["metrics"]
            return v

        try:
            log("复核批次计划，同时建立 USB 测试会话" if prepared else "解析任务，同时建立 USB 测试会话")
            with ThreadPoolExecutor(max_workers=2) as workers:
                planning = workers.submit(plan)
                link = workers.submit(boot)
                p, model_sec = planning.result()
                j["plan"] = p
                if p["uses_image"] and "sample" not in body:
                    j["sample"] = default_sample()
                setup = link.result()
            j["connection"] = dict(
                channel=getattr(d, "channel", None) or ("Hypium RPC" if d.link else "HDC Shell"),
                seconds=setup,
                planner_seconds=model_sec,
                parallel=True,
                reused=reused,
            )
            add("规划与连接", clock() - start)
            check()
            log("已生成 " + str(len(p["steps"])) + " 个动作 · " + j["connection"]["channel"])
            src = out = attached = turn = a = None
            if p.get("screen"):
                if not d.link or not getattr(d, "screen_reader", None):
                    raise RuntimeError(
                        "本任务明确要求本机识屏，需要本地识屏组件与 Hypium RPC，未执行手机动作。"
                    )
                log("已启用本机识屏复核，不向模型发送屏幕画面。")
            if p.get("context_image") and not p.get("agent"):
                d.plain_chain = True
            if p.get("agent") and j.get("conversation"):
                raise ValueError("智能体对话不支持自动清除，未操作手机。")
            if p.get("scope") == "state":
                t = clock()
                d.preflight_state()
                add("焦点预检", clock() - t)
            if p["uses_image"]:
                t = clock()
                name = valid(j["sample"])
                src = quality.load(SAMPLES / name)
                save_preview(src, f / "input.png")
                if j["auto_import"]:
                    d.import_sample(name, src)
                add("样图准备", clock() - t)
            explorer = None
            if p.get("navigation"):
                if not d.link:
                    raise RuntimeError("动态导航需要能验证前台窗口的 Hypium RPC 连接。")
                experience = getattr(d, "experience", None)
                enabled = experience is None or experience.snapshot()["enabled"]
                explorer = navigator.Navigator(
                    d,
                    choose=partial(usage.call, "route", self.decision_fn),
                    book=self.routes if enabled else None,
                    screen=p.get("screen") == "navigation",
                    ranking=getattr(session, "current_ranking", None)
                    if enabled and getattr(d, "fast_observe", False)
                    else None,
                )
                j["navigation"] = []
            for i, step in enumerate(p["steps"]):
                check()
                op, *args = step
                t = clock()
                action_started = t if op not in ("submit", "verify") else None
                trace = dict(action=op, start=round(t - start, 3))
                j["trace"].append(trace)
                v = None
                thinking = 0.0
                if op == "open":
                    token = getattr(session, "toolbar", None)
                    field_offer = getattr(session, "field_offer", None)
                    if session is not None:
                        session.toolbar = session.field_offer = None
                    opening = (
                        token.take(d, explorer.ranking, p["steps"][1])
                        if (token and reused and explorer and not j.get("conversation"))
                        else None
                    )
                    focus = d.focused_app() if explorer and not opening else None
                    if explorer and not opening and focus not in ("小艺", "桌面"):
                        raise RuntimeError("动态查找开始时未确认前台为小艺或桌面，已保留当前应用。")
                    if (
                        explorer
                        and p["steps"][1][0] in navigator.OPS
                        and not j.get("conversation")
                        and (opening or focus == "小艺")
                    ):
                        a = opening or d.page()
                    elif p.get("agent"):
                        a = d.agent_home()
                    elif (
                        field_offer
                        and reused
                        and editor.accepts(j, p)
                        and isinstance(d, Driver)
                        # The full initial page can rank public routes while
                        # the current reply is generated. A field cannot.
                        and getattr(session, "next_ranking", None) is None
                    ):
                        seed = field_offer.take(d)
                        a = d.chat(initial=seed) if seed else d.chat(quick=True)
                        if seed:
                            j["editor_transfer"] = d.editor_transfer
                    else:
                        a = d.chat(
                            quick=not p.get("context_image")
                            and not j.get("conversation")
                            and p["steps"][1][0] in ("type", "attach")
                            and not j["auto_import"]
                        )
                    if getattr(d, "entry_recovery", None):
                        j["entry_recovery"] = d.entry_recovery
                    upcoming = getattr(session, "next_ranking", None)
                    if (
                        upcoming is not None
                        and not j.get("conversation")
                        and p["steps"][1][0] == "type"
                        and not p.get("agent")
                        and callable(getattr(d, "prime_route", None))
                    ):
                        d.prime_route(a, upcoming)
                    for action in j.get("conversation", {}):
                        check()
                        t0 = clock()
                        entry = dict(action=action, status="unconfirmed")
                        j["preparation"].append(entry)
                        log("开始会话准备 · " + conversation.ACTIONS[action])
                        try:
                            a = d.reset_conversation(a, action)
                            entry["status"] = "confirmed"
                        finally:
                            entry["seconds"] = round(clock() - t0, 3)
                            add("会话准备", clock() - t0)
                        log("已确认 · " + conversation.ACTIONS[action])
                elif op == "agent":
                    a = d.select_agent(a, args[0])
                elif op == "attach":
                    a = d.attach(a, name, src)
                    attached = src
                elif op == "type":
                    if not a or (turn and not attached):
                        # Only a plain text follow-up may use the small, newly acquired selector.
                        if (
                            turn
                            and turn["kind"] == "text"
                            and not attached
                            and not p.get("agent")
                            and callable(getattr(d, "next_composer", None))
                        ):
                            a = d.next_composer()
                        else:
                            a = d.page()
                    prompt = args[0]
                    a = d.fill(a, prompt, attached)
                    if attached is not None and hasattr(d, "selected_at"):
                        j["attachment"] = dict(
                            after_pick=round(clock() - d.selected_at, 3),
                            loading_after_input=getattr(d, "upload_tail", 0),
                        )
                elif op == "submit":
                    kind = args[0]
                    turn = dict(
                        prompt=prompt,
                        kind=kind,
                        has_image=attached is not None,
                        send_at=round(t - start, 3),
                    )
                    if p.get("context_image") and j["turns"]:
                        turn["source_turn"] = 1
                        turn["source_sha256"] = j["turns"][0]["preview_sha256"]
                    j["turns"].append(turn)
                    if kind == "state":
                        data, elapsed = d.send_state(a, prompt, p["expect"])
                        turn["foreground"] = data
                        a = out = cost = None
                    else:
                        proof_required = (
                            p.get("screen") == "reply" and kind == "text" and len(j["turns"]) == p["turns"]
                        )
                        upcoming = getattr(session, "next_ranking", None)
                        if (
                            upcoming is not None
                            and kind == "text"
                            and not upcoming.offered
                            and d.link
                            and getattr(d, "fast_observe", False)
                            and not attached
                            and (not getattr(d, "experience", None) or d.experience.snapshot()["enabled"])
                        ):
                            d.lookahead = upcoming
                        if (
                            upcoming is not None
                            and not proof_required
                            and d.link
                            and kind == "text"
                            and not attached
                            and len(j["turns"]) == p["turns"]
                            and getattr(d, "fast_observe", False)
                            and isinstance(d, Driver)
                            and not getattr(d, "agent", None)
                            and not j.get("conversation")
                            and (not getattr(d, "experience", None) or d.experience.snapshot()["enabled"])
                        ):
                            session.toolbar = d.next_toolbar = toolbar.Transfer(upcoming)
                        if (
                            session is not None
                            and retain
                            and kind == "text"
                            and not attached
                            and len(j["turns"]) == p["turns"]
                            and upcoming is None
                            and isinstance(d, Driver)
                            and editor.permitted(d)
                            and not any(p.get(k) for k in ("scope", "agent", "uses_image", "context_image"))
                            and not any(j.get(k) for k in ("conversation", "demonstration", "auto_import"))
                        ):
                            d.next_field = editor.Transfer()
                        if proof_required:
                            d.screen_reply = True
                            d.screen_proof = None
                        try:
                            a, out, elapsed, cost = d.send(a, prompt, kind)
                        finally:
                            if kind == "text" and isinstance(getattr(d, "reply_evidence", None), dict):
                                turn["reply_evidence"] = d.reply_evidence
                        scroll = turn.get("reply_evidence", {}).get("scroll_seconds", 0)
                        if scroll:
                            scroll = max(0, min(scroll, elapsed - getattr(d, "last_click", 0)))
                            add("回看核验", scroll)
                            add("操作", scroll)
                            elapsed -= scroll
                        if proof_required:
                            proof = getattr(d, "screen_proof", None) or {}
                            turn["screen_proof"] = proof
                            spent = proof.get("ms", 0) / 1000
                            add("屏幕复核", spent)
                            add("操作", spent)
                            log(screenreader.verify_reply(proof, out)["reason"])
                    turn["observed"] = True
                    bank = getattr(d, "experience", None)
                    if bank and kind != "state":
                        bank.record(kind, elapsed)
                    turn.update(wait=round(elapsed, 3), click=round(getattr(d, "last_click", 0), 3))
                    if cost:
                        turn["cost"] = cost
                        j["cost"] = " · ".join(x["cost"] for x in j["turns"] if x.get("cost"))
                    add({"image": "出图", "state": "前台观察", "text": "等回复"}[kind], elapsed)
                    if kind == "state":
                        log("已记录焦点变化，准备独立验收")
                    elif kind == "image":
                        if out is None and getattr(d, "no_image", None):
                            turn["no_image"] = d.no_image
                            log("本轮返回了文字，未观察到图片。")
                        else:
                            intermediate = p.get("context_image") and len(j["turns"]) == 1
                            filename = "generated.png" if intermediate else "result.png"
                            save_preview(out, f / filename)
                            turn["preview"] = filename
                            if p.get("context_image"):
                                turn["preview_sha256"] = imagechain.checksum(f / filename)
                            if intermediate:
                                src = out
                            if getattr(d, "image_proof", None):
                                turn["image_proof"] = dict(d.image_proof)
                        add("截图复核", max(0, clock() - t - elapsed))
                    else:
                        turn["answer"] = j["answer"] = out
                    attached = None
                    if kind != "state" and out is not None:
                        log("已读取本轮" + ("图片预览" if kind == "image" else "稳定回复"))
                elif op == "verify":
                    mode, criterion = args
                    log("按本轮验收要求核对结果")
                    if grading.eligible(
                        j,
                        p,
                        i,
                        session is not None and retain and getattr(session, "parallel_grades", False),
                    ):
                        # The next case cannot use this result. Hand off only the
                        # captured, immutable evidence after releasing the driver.
                        if isinstance(getattr(d, "next_field", None), editor.Transfer):
                            session.field_offer = d.next_field
                        j["parallel_grade"] = {"finished": False}
                        j["reason"] = "已采集本轮回复，正在并行验收。"
                        trace["seconds"] = 0
                        break
                    if turn["kind"] == "state":
                        v = foreground.evaluate(turn["foreground"], criterion)
                        if v["status"] == "pass" and bank:
                            bank.record("state", v["transition_ms"] / 1000)
                    elif (
                        turn["kind"] == "text"
                        and p.get("screen") == "reply"
                        and len(j["turns"]) == p["turns"]
                        and screenreader.verify_reply(turn.get("screen_proof"), turn["answer"])["status"]
                        != "pass"
                    ):
                        v = screenreader.verify_reply(turn.get("screen_proof"), turn["answer"])
                    elif turn["kind"] == "text":
                        try:
                            v = usage.call(
                                "judge",
                                self.judge_fn,
                                turn["prompt"] if len(j["turns"]) < p["turns"] else j["task"],
                                j["turns"][:-1],
                                cloud.assessment_turn(j["task"], turn, j["checks"]),
                                mode,
                                criterion,
                                self.planner,
                            )
                        except (RuntimeError, ValueError) as ex:
                            v = dict(status="review", reason=str(ex))
                    elif turn.get("no_image"):
                        v = recheck.missing_image(turn)
                    elif (
                        p.get("context_image")
                        and not p.get("agent")
                        and not imagechain.verified_turn(turn, len(j["turns"]))
                    ):
                        v = recheck.unsure("缺少普通对话的本轮新图、同窗或来源核验记录，已停止。")
                    elif mode == "generated":
                        v = recheck.generated(out)
                    else:
                        v = inspect_image(
                            src if turn["has_image"] or turn.get("source_turn") else None,
                            out,
                            criterion,
                            mode,
                            turn,
                        )
                    v = {**v, "criterion": criterion, "mode": mode, "turn": len(j["turns"])}
                    add("验收", clock() - t)
                elif op in navigator.OPS:
                    log("按当前页面查找 · " + "、".join(args))
                    a, v, journey = explorer.seek(a, step)
                    j["navigation"].append(journey)
                    if journey.get("screens"):
                        add("屏幕复核", sum(x["ms"] for x in journey["screens"]) / 1000)
                    if journey.get("ranking"):
                        trace["ranking"] = journey["ranking"]
                        log("沿用预排的候选顺序，已重新核对实际界面与入口。")
                    thinking = journey["decision_ms"] / 1000
                    add("动态决策", thinking)
                    trace.update(decisions=journey["decisions"], moves=len(journey["trace"]))
                    v.update(mode=op, criterion=" · ".join(args))
                    if not journey["restored"]:
                        j["recovery"] = dict(ok=False, action="navigation", reason=v["reason"], seconds=0)
                    check()
                elif op in cloud.UI_OPS:
                    log(
                        dict(
                            tap="点击", back="返回", swipe="滑动", visible="检查可见", absent="检查不可见"
                        )[op]
                        + " "
                        + "".join(args)
                    )
                    if i and p["steps"][i - 1][0] == "verify":
                        a = d.page()
                    a, v = d.navigate(a, op, *args)
                    if v:
                        v.update(mode=op, criterion=args[0])
                else:
                    raise ValueError("不支持的测试动作。")
                if op not in ("submit", "verify"):
                    add("操作", max(0, clock() - t - thinking))
                    action_started = None
                trace["seconds"] = round(clock() - t, 3)
                if v:
                    j["checks"].append(v)
                    log(
                        ("通过" if v["status"] == "pass" else "失败" if v["status"] == "fail" else "待复核")
                        + " · "
                        + v["reason"]
                    )
                    if op == "verify" and turn["kind"] == "state":
                        check()
                        t0 = clock()
                        try:
                            recovery = d.restore_state(turn["foreground"])
                        except InterruptedError:
                            raise
                        except (RuntimeError, OSError, EOFError, ValueError):
                            recovery = dict(
                                ok=False, action="interrupted", reason="未能确认已返回小艺，已保留现场。"
                            )
                        recovery["seconds"] = round(clock() - t0, 3)
                        j["recovery"] = recovery
                        add("返回小艺", clock() - t0)
                        log(recovery["reason"])
                        restored = foreground.return_check(j["task"], recovery)
                        if restored:
                            j["checks"].append(restored)
                    # A required prior check must pass before a cross-app handoff.
                    if v["status"] == "fail" or (
                        v["status"] != "pass"
                        and (v.get("mode") in ("generated", *navigator.OPS) or p.get("scope") == "state")
                    ):
                        break
            check()
            if j.get("parallel_grade"):
                return
            status = max(
                (v["status"] for v in j["checks"]), key=lambda v: {"pass": 0, "review": 1, "fail": 2}[v]
            )
            summary = " ".join(v["reason"] for v in j["checks"] if v["status"] == status)
            if status == "pass" and len(j["checks"]) > 1 and not j["turns"]:
                summary = f"全部 {len(j['checks'])} 项界面检查通过。"
            j.update(status=status, reason=summary)
        except InterruptedError as ex:
            j.update(status="stopped", reason=str(ex))
        except (RuntimeError, ValueError, EOFError, OSError) as ex:
            j.update(status="error", reason=str(ex)[:300])
        except Exception as ex:
            j.update(status="error", reason="执行异常 " + type(ex).__name__ + "，请核对现场。")
        finally:
            try:
                if action_started is not None:
                    # Keep interrupted work in the operation budget. Never
                    # let an exception make a device look faster.
                    spent = clock() - action_started
                    add("操作", max(0, spent - thinking))
                    trace.update(seconds=round(spent, 3), interrupted=True)
                if d:
                    t = clock()
                    held = False
                    try:
                        if (
                            session is not None
                            and retain
                            and (
                                j.get("status") in ("pass", "fail", "review")
                                or (j.get("status") == "running" and j.get("parallel_grade"))
                            )
                            and not self.stop.is_set()
                            and j.get("recovery", {}).get("ok", True)
                        ):
                            held = session.retain(d)
                        clean = None if held else d.close()
                    except Exception:
                        clean = False
                    j["released"] = clean
                    if held:
                        j["connection"]["retained"] = True
                        j["events"].append("仅为本批次下一条保留 USB 通道，将重新核对设备和界面。")
                    else:
                        if not clean:
                            j["events"].append("未能确认 USB 测试会话已完全释放。")
                        add("释放连接", clock() - t)
                if meter:
                    j["sensing"] = meter.summary(j)
                add("总计", clock() - start)
                if j["status"] not in ("pass", "fail", "review"):
                    j["events"].append(j["reason"])
                j["model_usage"] = usage.summary()
                report(j)
            finally:
                with self.lock:
                    self.active = None
