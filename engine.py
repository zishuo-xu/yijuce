import datetime
import hmac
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

import agency
import anticipation
import checkpoints
import cloud
import connection
import control
import conversation
import destinations
import dialogue
import editor
import foreground
import grading
import imagechain
import inquiry
import intent
import jev
import livefields
import localprofile
import localvision
import modelmeter
import nativegoals
import nativework
import navigator
import quality
import recheck
import recording
import screenreader
import sensing
import supervision
import toolbar
from batches import BatchQueue
from cases import fixed_inputs
from device import ROOT, Driver
from interaction import Exchange, Message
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
    if item := supervision.outcome(j):
        j["outcome"] = item
    (f / "report.html").write_text(render(f, j))
    atomic(f / "run.json", j)


def prepare_handoff(d, session, p, j, retain, message, has_attachment):
    """Speculation is local. Never alter the current message or issue an action."""
    kind = message.expect
    proof_required = message.screen
    last = len(j["turns"]) == p["turns"]
    upcoming = getattr(session, "next_ranking", None)
    if (
        upcoming is not None
        and kind == "text"
        and not upcoming.offered
        and d.link
        and getattr(d, "fast_observe", False)
        and not has_attachment
        and (not getattr(d, "experience", None) or d.experience.snapshot()["enabled"])
    ):
        d.lookahead = upcoming
    if (
        upcoming is not None
        and not proof_required
        and d.link
        and kind == "text"
        and not has_attachment
        and last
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
        and not has_attachment
        and last
        and upcoming is None
        and isinstance(d, Driver)
        and editor.permitted(d)
        and not any(p.get(k) for k in ("scope", "agent", "uses_image", "context_image"))
        and not any(j.get(k) for k in ("conversation", "demonstration", "auto_import"))
    ):
        d.next_field = editor.Transfer()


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
        self.request_index = {}
        self.planner_revision = 0
        self.preview_epoch = os.urandom(32)
        # Explicit split configurations from earlier versions remain opt-in.
        self.planner = self.env("PLAN")
        self.vision = self.env("VISION")
        self.shared_model = not self.planner and not self.vision
        if os.getenv("XY_MODEL_URL"):
            if not self.shared_model:
                raise ValueError("单模型配置与旧版分项配置不能同时启用。")
            self.planner = cloud.adapter(
                os.environ["XY_MODEL_URL"], os.getenv("XY_MODEL_ID", ""), os.getenv("XY_MODEL_KEY", "")
            )
        elif self.shared_model:
            self.planner = localprofile.model()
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
            self.shared_model = False
            self.preview_epoch = os.urandom(32)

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
                return dict(local_mlx=True, model="本机 MLX")
            raise ValueError("模型选项不受支持，或本机模型未安装。")
        if set(data) - {"url", "model", "key"} or not all(
            isinstance(data.get(v, ""), str) for v in ("url", "model", "key")
        ):
            raise ValueError("模型参数格式错误。")
        return cloud.adapter(data.get("url", ""), data.get("model", ""), data.get("key", ""))

    @staticmethod
    def explicit_model(api):
        return api or {"provider": "opencode-go", "model": cloud.MODEL}

    def image_api(self):
        """Resolve an endpoint only. The caller still needs an explicit visual request."""
        if self.vision or not self.shared_model:
            return self.vision
        return self.explicit_model(self.planner)

    def image_ready(self):
        return bool(self.vision) or (self.shared_model and self.text_configured())

    def choose(self, payload):
        def primary(data):
            return cloud.ask(navigator.SYSTEM, data, self.planner)

        return self.hybrid.choose(payload, primary) if self.hybrid else primary(payload)

    def assess(self, *args, **kwargs):
        if self.hybrid and self.hybrid.scope == "all":
            return cloud.judge(*args, arbiter=self.hybrid, **kwargs)
        return cloud.judge(*args, **kwargs)

    def decision_state(self):
        return self.hybrid.describe() if self.hybrid else {"mode": "planner"}

    def decision_ready(self):
        if self.hybrid and self.hybrid.fault:
            raise RuntimeError(self.hybrid.fault)

    def config(self, body):
        with self.lock:
            if self.active or self.batches.active:
                raise RuntimeError("请等待当前任务结束。")
            if not isinstance(body, dict) or set(body) - {"model", "planner", "vision", "decision"}:
                raise ValueError("请检查模型参数。")
            shared = self.shared_model
            if "model" in body:
                if body["model"] is None or {"planner", "vision"} & body.keys():
                    raise ValueError("请只指定一个模型。")
                planner = self.provider(body["model"], text=True)
                vision = None
                shared = True
            else:
                planner = self.provider(body["planner"], text=True) if "planner" in body else self.planner
                vision = self.provider(body["vision"], text=False) if "vision" in body else self.vision
                if {"planner", "vision"} & body.keys():
                    shared = False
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
            if body:
                self.preview_epoch = os.urandom(32)
            self.planner, self.vision, self.hybrid = planner, vision, candidate
            self.shared_model = shared
            return probe.summary()

    def check_model(self, body):
        """Probe a candidate with public fixtures only, before changing any configuration."""
        if not isinstance(body, dict):
            raise ValueError("请检查要测试的模型。")
        legacy = set(body) == {"planner"}
        if not legacy and (
            set(body) - {"scope", "model"}
            or body.get("scope", "connection") != "connection"
            or ("model" in body and body["model"] is None)
        ):
            raise ValueError("请只指定要测试的模型。")
        key = "planner" if legacy else "model"
        with self.lock:
            if self.active or self.batches.active:
                raise RuntimeError("请等待当前测试结束。")
            api = self.provider(body[key], text=True) if key in body else self.planner
        name = api["model"] if api else cloud.MODEL
        probe = cloud.probe if legacy else connection.probe
        if api and api.get("local_mlx"):
            with localvision.session(api) as local:
                return probe(local, name)
        return probe(api if legacy else self.explicit_model(api), name)

    def offer(self, case):
        """Bind an existing capability to the goal. No effect or new cache entry."""
        if (
            self.planner_fn is not cloud.plan
            or self.app_name != "小艺"
            or not cloud.compact(self.planner)
            or os.getenv("XY_DISABLE_COMPACT_PLANNING") == "1"
            or any(case.get(k) for k in ("sample", "inputs", "demonstration", "visual", "auto_import"))
        ):
            return None
        task = case["task"]
        if livefields.requested(task) or nativegoals.requested(task) or inquiry.parse(task):
            return None
        with self.lock:
            key = (task, ())
            item = self.cache.get(key)
            if (item and 0 <= time.monotonic() - item[0] < intent.TTL) or (
                self.planner_revision,
                key,
            ) in self.pending_plans:
                return None
        proposal = foreground.bind(task) or dialogue.alternatives(task) or dialogue.propose(task)
        if not proposal:
            return None
        if isinstance(proposal, dialogue.Proposal) and any(
            name not in proposal.questions[0] for name in dialogue.outputs(task)
        ):
            # A verbatim slice may have lost a requested result with the rubric.
            # Only the full planner can rephrase this question.
            return None
        try:
            result = cloud.validate(proposal.compile(), task, self.app_name)
        except ValueError:
            return None
        if isinstance(proposal, dialogue.Alternative):
            return (
                proposal
                if result.get("conditional")
                and result["turns"] == 2
                and not any(
                    result.get(k)
                    for k in ("agent", "scope", "screen", "uses_image", "navigation", "context_image")
                )
                else None
            )
        if isinstance(proposal, foreground.Invocation):
            return proposal if result.get("scope") == "state" and result["turns"] == 1 else None
        if (
            result.get("screen")
            or result.get("scope")
            or result.get("navigation")
            or result["uses_image"]
            or result["turns"] != len(proposal.questions)
        ):
            return None
        return proposal

    def prime(self, proposals, stop=None):
        """Commit independent, fully bound plans. A concurrent preview always wins."""
        with self.lock:
            revision = self.planner_revision
            api = self.planner
        if not cloud.compact(api):
            return 0
        if stop and stop.is_set():
            raise InterruptedError("已停止规划。")
        try:
            approved = dialogue.approvals(proposals, cloud.ask, api)
        except cloud.ModelResponseError:
            # A schema miss can fall back to per-goal planning on the same channel.
            return 0
        applied = 0
        with self.lock:
            if self.planner_revision != revision or (stop and stop.is_set()):
                raise InterruptedError("规划期间配置已变化或用户已停止，未提交候选。")
            for i in sorted(approved):
                prop = proposals[i]
                key = (prop.goal, ())
                saved = self.cache.get(key)
                if (saved and 0 <= time.monotonic() - saved[0] < intent.TTL) or (
                    revision,
                    key,
                ) in self.pending_plans:
                    continue
                plan = cloud.validate(prop.compile(), prop.goal, self.app_name)
                self._cache_plan(key, plan)
                applied += 1
        return applied

    def _cache_plan(self, key, plan):
        if len(self.cache) >= 128 and key not in self.cache:
            self.cache.pop(next(iter(self.cache)))
        self.cache[key] = (time.monotonic(), deepcopy(plan))

    def preview(self, task, inputs=None, demonstration=None):
        if not isinstance(task, str) or not 1 <= len(task.strip()) <= 1200:
            raise ValueError("请填写 1 至 1200 字的测试目标。")
        inputs = fixed_inputs(inputs)
        if inputs or demonstration:
            import branches

            if branches.parse(task):
                raise ValueError("条件追问不能套用固定输入或录屏，请保留原始测试目标。")
        if demonstration is not None:
            demonstration = recording.normalize(demonstration, task, inputs)
            recording.ready(demonstration)
        offer = self.offer(dict(task=task, inputs=inputs, demonstration=demonstration))
        key = (task, tuple(inputs or []))
        with self.lock:
            api = self.planner
            token = (self.planner_revision, key)
            cached = self.cache.get(key)
            if cached and time.monotonic() - cached[0] < intent.TTL:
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
                raw = (
                    offer.compile()
                    if offer and offer.literal and cloud.compact(api)
                    else self.planner_fn(task, api, **kwargs)
                )
                plan = cloud.validate(raw, task, self.app_name)
                if inputs and [step[1] for step in plan["steps"] if step[0] == "type"] != inputs:
                    raise ValueError("计划与固定输入不一致，已在操作手机前停止。请先预览计划。")
                with self.lock:
                    if token[0] == self.planner_revision:
                        self._cache_plan(key, plan)
                shared.set_result(plan)
            except BaseException as exc:
                shared.set_exception(exc)
                raise
            finally:
                with self.lock:
                    self.pending_plans.pop(token, None)
        result = cloud.validate(deepcopy(shared.result()), task, self.app_name)
        return recording.align(result, demonstration)

    def describe_plan(self, task, inputs=None, demonstration=None):
        """Bind a preview to this process, its configuration and the validated actions."""
        with self.lock:
            epoch = self.preview_epoch
        plan = self.preview(task, inputs, demonstration)
        with self.lock:
            if epoch != self.preview_epoch:
                raise ValueError("模型配置在预览期间已改变，请重新预览。")
            demo = recording.normalize(demonstration, task, inputs) if demonstration is not None else None
            return dict(
                protocol=intent.PROTOCOL,
                plan=plan,
                **intent.describe(plan),
                plan_id=intent.plan_id(epoch, task, inputs, demo, plan),
            )

    def bound_plan(self, token, task, inputs, demo):
        """Called inside the start lock. An expired preview must never cause a fresh model call."""
        invalid = "预览已过期或内容、模型有变化。请重新预览后再运行。"
        if not isinstance(token, str) or not re.fullmatch("p1_[a-f0-9]{64}", token):
            raise ValueError(invalid)
        cached = self.cache.get((task, tuple(inputs or [])))
        if cached is None or time.monotonic() - cached[0] >= intent.TTL:
            raise ValueError(invalid)
        plan = recording.align(cloud.validate(deepcopy(cached[1]), task, self.app_name), demo)
        if not hmac.compare_digest(token, intent.plan_id(self.preview_epoch, task, inputs, demo, plan)):
            raise ValueError(invalid)
        return plan

    def text_configured(self):
        """Report local configuration only. Do not contact or expose the provider."""
        if self.planner and self.planner.get("provider") != "opencode-go":
            return True
        try:
            key = cloud.credential()
            return isinstance(key, str) and bool(key.strip())
        except (RuntimeError, OSError, TypeError, ValueError):
            return False

    def state(self):
        with self.lock:
            ready = self.text_configured()
            image = self.image_api() if ready or self.vision else None
            return dict(
                active=self.active,
                decision=self.decision_state(),
                batch=self.batches.active,
                app=self.app_name,
                text_configured=ready,
                model_shared=self.shared_model and not self.vision,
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
                vision=image["model"] if image else None,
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

    def lookup_request(self, request_id):
        # Submitted jobs keep their request ID. Index the ID only, never cache
        # changing evidence. Newly imported or restarted jobs are discovered lazily.
        with self.lock:
            for path in REPORTS.glob("*/run.json"):
                if path not in self.request_index:
                    data = json.loads(path.read_text())
                    self.request_index[path] = data.get("request_id")
                if self.request_index[path] == request_id:
                    return json.loads(path.read_text())
        return None

    def start(self, body, *, owner=None, prepared=None, session=None, retain=False):
        with self.lock:
            if "actions" in body or "steps" in body or "plan" in body:
                raise ValueError("请先预览操作，仅凭预览编号启动。")
            if owner != self.batches.active:
                raise RuntimeError("手机正由批量测试占用。")
            preparation = conversation.options(body)
            asset = nativework.check_files(body, [body.get("task")])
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
                data = self.lookup_request(request_id)
                if data is not None:
                    if data.get("conversation", {}) != preparation or any(
                        data.get(k) != v
                        for k, v in [
                            ("task", body.get("task")),
                            ("document_sha", asset.sha if asset else None),
                            ("inputs", inputs),
                            ("demonstration", demo),
                            ("sample", body.get("sample", data.get("sample"))),
                            ("visual_requested", body.get("visual") is True),
                            ("auto_import", body.get("auto_import") is True),
                            ("plan_id", body.get("plan_id")),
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
            if "plan_id" in body:
                if owner is not None or prepared is not None:
                    raise ValueError("不能覆盖批次已有计划。")
                prepared = self.bound_plan(body["plan_id"], task, inputs, demo)
            if body.get("visual") is True and not self.image_ready():
                raise ValueError("请先配置支持图片输入的模型。")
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
            if asset:
                job["document_sha"] = asset.sha
            if "plan_id" in body:
                job["plan_id"] = body["plan_id"]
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
        wall_start = time.time()
        timing = {}
        d = meter = None
        ticket = grade = None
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
            self.routes.scope(getattr(d, "id", None))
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
            vision = self.image_api() if j.get("visual_requested") else None
            if vision:
                log("用选定模型核对图片")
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
            log(
                "复核已生成的计划，同时建立 HDC 测试会话" if prepared else "解析任务，同时建立 HDC 测试会话"
            )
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
            if p.get("native"):
                asset = nativework.check_files(body, [j["task"]])
                if (asset.sha if asset else None) != j.get("document_sha") or j.get("conversation"):
                    raise ValueError("当前文档与提请执行的材料不符，或任务包含会话清理。")
                nativework.run(d, j, f, asset, self.planner, usage, add, start, log)
                return
            if p.get("screen"):
                if not d.link or not getattr(d, "screen_reader", None):
                    raise RuntimeError(
                        "本任务明确要求本机识屏，需要本地识屏组件与 Hypium RPC，未执行手机动作。"
                    )
                log("已启用本机识屏复核，不向模型发送屏幕画面。")
            if p.get("context_image") and not p.get("agent"):
                d.plain_chain = True
            if (p.get("agent") or p.get("destination")) and j.get("conversation"):
                raise ValueError("智能体对话不支持自动清除，未操作手机。")
            if isinstance(d, Driver):
                d.allow_field_probe = bool(
                    session is not None
                    and (retain or reused)
                    and not any(p.get(k) for k in ("scope", "agent", "uses_image", "context_image"))
                    and not j.get("conversation")
                    and not j.get("auto_import")
                    and ["submit", "text"] in p["steps"]
                )
            if p.get("scope") == "state":
                t = clock()
                d.preflight_state()
                add("焦点预检", clock() - t)
            if p["uses_image"]:
                t = clock()
                name = valid(j["sample"])
                src = quality.load(SAMPLES / name)
                save_preview(src, f / "input.png")
                attachment_sha256 = imagechain.checksum(f / "input.png")
                if j["auto_import"]:
                    d.import_sample(name, src)
                add("样图准备", clock() - t)
            explorer = None
            field_adapter = None
            if p.get("panel"):
                field_adapter = livefields.Field(d, p)
                j["navigation"] = [field_adapter.visit.report]
            elif p.get("navigation"):
                if not d.link:
                    raise RuntimeError("动态导航需要能验证前台窗口的 Hypium RPC 连接。")
                experience = getattr(d, "experience", None)
                enabled = experience is None or experience.snapshot()["enabled"]
                explorer = navigator.Navigator(
                    d,
                    choose=partial(usage.call, "route", self.decision_fn),
                    book=self.routes if enabled else None,
                    interest=getattr(session, "interest", ()) or (),
                    screen=p.get("screen") == "navigation",
                    ranking=getattr(session, "current_ranking", None)
                    if enabled and getattr(d, "fast_observe", False)
                    else None,
                )
                j["navigation"] = []
            inline = {}

            def decide_live(payload, system=agency.DECIDE):
                before = clock()
                try:
                    return usage.call("route", cloud.ask, system, payload, self.planner)
                finally:
                    add("动态决策", clock() - before)

            draft = (
                inquiry.Draft(j["task"])
                if p.get("inquiry")
                and not self.hybrid
                and self.judge_fn in (self.assess, cloud.judge)
                and cloud.compact(self.planner)
                and os.getenv("XY_DISABLE_JOINT_INQUIRY") != "1"
                else None
            )

            def follow_up(ev, aim):
                ask = partial(decide_live, system=inquiry.SYSTEM)
                return draft.take(ev, aim, ask) if draft else inquiry.compose(ev, aim, ask)

            agenda = control.Agenda(
                p["steps"],
                share=navigator.may_share(j["task"], p),
                resolve=decide_live if p.get("semantic_choice") else None,
                inquire=follow_up if p.get("inquiry") else None,
            )
            while request := agenda.next(control.Evidence.latest(j["turns"], j["checks"])):
                check()
                i = request.index
                step = p["steps"][i]
                op, args = request.tool, request.args
                proofs = {}
                t = clock()
                action_started = t if op not in ("submit", "verify") else None
                trace = dict(action=op, start=round(t - start, 3))
                j["trace"].append(trace)
                if request.reason:
                    trace["planned"] = step[0]
                    j.setdefault("adaptations", []).append(request.public())
                    log(request.reason)
                v = None
                thinking = 0.0
                if op == "stop":
                    v = dict(
                        status="review",
                        mode=step[0],
                        criterion="按已核实的上一轮完整回复选取追问",
                        reason=request.reason,
                    )
                elif op == "reuse":
                    # A shared proof substitutes for reads, never for product acceptance.
                    journey = request.proof
                    j["navigation"].append(journey)
                    v = navigator.check_record(j["navigation"], len(j["navigation"]) - 1, step)
                    trace.update(decisions=0, moves=0, shared_from=journey["shared_from"])
                    v.update(mode=step[0], criterion=" · ".join(args))
                elif op == "open":
                    token = getattr(session, "toolbar", None)
                    field_offer = getattr(session, "field_offer", None)
                    if session is not None:
                        session.toolbar = session.field_offer = None
                    opening = (
                        token.take(d, explorer.ranking, p["steps"][1])
                        if (token and reused and explorer and not j.get("conversation"))
                        else None
                    )
                    if p.get("destination"):
                        opening = (
                            destinations.take_home(d) if reused and not j.get("conversation") else None
                        )
                    focus = d.focused_app() if explorer and not opening else None
                    if explorer and not opening and focus not in ("小艺", "桌面"):
                        raise RuntimeError("动态查找开始时未确认前台为小艺或桌面，已保留当前应用。")
                    if field_adapter:
                        if not d.link or (not opening and not d.navigation_window()):
                            raise RuntimeError("请从小艺普通对话的空输入框开始。")
                        a = opening or d.page()
                    elif (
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
                elif op == "field" and field_adapter:
                    log("核对专用页面、空输入框与目标语言 · " + " · ".join(args))
                    a = field_adapter.open(a)
                elif op == "agent":
                    a = d.select_agent(a, args[0])
                elif op == "attach":
                    a = d.attach(a, name, src)
                    attached = src
                elif op == "type":
                    # The validator requires adjacent type/submit. One object owns
                    # the draft and the corresponding observation across both timings.
                    kind = p["steps"][i + 1][1]
                    message = Message(
                        text=args[0],
                        expect=kind,
                        target=p.get("expect") if kind == "state" else None,
                        screen=bool(
                            p.get("screen") == "reply"
                            and kind == "text"
                            and len(j["turns"]) + 1 == p["turns"]
                        ),
                    )
                    exchange = Exchange(field_adapter or d, message)
                    if field_adapter:
                        exchange.receipt["field_evidence"] = field_adapter.evidence
                    if step[0] == "inquire" and request.proof:
                        exchange.receipt["inquiry"] = request.proof
                    if request.alternative is not None:
                        exchange.receipt["choice"] = dict(
                            source=request.source, alternative=request.alternative
                        )
                    exchange.prepare(
                        a,
                        previous_kind=turn["kind"] if turn else None,
                        attachment=attached,
                        allow_fast_read=not p.get("agent"),
                    )
                    if attached is not None and hasattr(d, "selected_at"):
                        j["attachment"] = dict(
                            after_pick=round(clock() - d.selected_at, 3),
                            loading_after_input=getattr(d, "upload_tail", 0),
                        )
                elif op == "submit":
                    if args[0] != exchange.message.expect:
                        raise ValueError("草稿与观察类型不一致，未发送。")
                    kind = exchange.message.expect
                    turn = exchange.receipt
                    if kind == "text" and turn["has_image"]:
                        turn["attachment_sha256"] = attachment_sha256
                    turn["send_at"] = round(t - start, 3)
                    if p.get("context_image") and j["turns"]:
                        turn["source_turn"] = 1
                        turn["source_sha256"] = j["turns"][0]["preview_sha256"]
                    j["turns"].append(turn)
                    if kind != "state" and not field_adapter:
                        prepare_handoff(d, session, p, j, retain, exchange.message, turn["has_image"])
                    if (
                        kind == "text"
                        and not field_adapter
                        and isinstance(d, Driver)
                        and d.link
                        and getattr(d, "fast_observe", False)
                    ):
                        ticket = d.grading_ticket = anticipation.prepare(self, j, p, i, usage)
                    try:
                        result = exchange.submit()
                    except BaseException:
                        if field_adapter:
                            spent = clock() - t
                            trace.update(seconds=round(spent, 3), interrupted=True)
                            # Unconfirmed submissions never enter latency percentiles.
                            # Keep the attempted operation and wait visible separately.
                            paste = field_adapter.paste_start
                            wait = (
                                max(0, clock() - paste - field_adapter.last_click)
                                if paste is not None
                                else 0
                            )
                            add("操作", max(0, spent - wait))
                            if wait:
                                add("等回复", wait)
                        raise
                    a, out, elapsed, cost = result.page, result.value, result.seconds, result.cost
                    scroll = turn.get("reply_evidence", {}).get("scroll_seconds", 0)
                    if scroll:
                        scroll = max(0, min(scroll, elapsed - result.click))
                        add("回看核验", scroll)
                        add("操作", scroll)
                        elapsed -= scroll
                    if exchange.message.screen:
                        proof = turn["screen_proof"]
                        spent = proof.get("ms", 0) / 1000
                        add("屏幕复核", spent)
                        add("操作", spent)
                        log(screenreader.verify_reply(proof, out)["reason"])
                    bank = getattr(d, "experience", None)
                    if bank and kind != "state":
                        bank.record(kind, elapsed)
                    turn.update(wait=round(elapsed, 3), click=round(result.click, 3))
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
                    if field_adapter:
                        t0 = clock()
                        recovery = dict(ok=False, action="field", reason="未能核对返回原页面。")
                        j["recovery"] = recovery
                        try:
                            field_adapter.restore()
                            recovery.update(
                                ok=True, reason="已读到稳定结果，确认返回原功能页和小艺普通对话。"
                            )
                        except InterruptedError:
                            raise
                        except (RuntimeError, ValueError, EOFError, OSError) as ex:
                            recovery.update(reason=str(ex)[:180])
                        finally:
                            spent = clock() - t0
                            recovery["seconds"] = round(spent, 3)
                            add("返回小艺", spent)
                        log(recovery["reason"])
                        if not livefields.verify(p, turn, j["navigation"], recovery):
                            v = recheck.unsure("缺少专用页面、原文、稳定结果或返回证据。")
                            v.update(mode="field", criterion=" · ".join(p["steps"][1][1:]))
                    attached = None
                    if kind != "state" and out is not None:
                        log("已读取本轮" + ("图片预览" if kind == "image" else "稳定回复"))
                elif op == "verify":
                    mode, criterion = args
                    log("按本轮验收要求核对结果")
                    if ticket:
                        offered = ticket.future is not None
                        grade = ticket.claim(turn)
                        if offered and grade is None:
                            turn["early_grade"] = {"matched": False}
                        ticket.close()
                        d.grading_ticket = ticket = None
                    if (
                        session is not None
                        and retain
                        and isinstance(getattr(d, "next_field", None), editor.Transfer)
                    ):
                        # A local proof can complete immediately and still leave
                        # a valid one-use seed. Slow or intervening work expires it.
                        session.field_offer = d.next_field
                    evidence_ready = not field_adapter or livefields.verify(
                        p, turn, j["navigation"], j.get("recovery")
                    )
                    if evidence_ready and grading.eligible(
                        j,
                        p,
                        i,
                        session is not None and retain and getattr(session, "parallel_grades", False),
                    ):
                        # The next case cannot use this result. Hand off only the
                        # captured, immutable evidence after releasing the driver.
                        session.prepared_grade, grade = grade, None
                        j["parallel_grade"] = {"finished": False}
                        j["reason"] = "已采集本轮回复，正在并行验收。"
                        trace["seconds"] = 0
                        break
                    if not evidence_ready:
                        v = recheck.unsure("原文、译文或返回证据不完整，未提交模型。")
                    elif grade is not None:
                        v = anticipation.resolve(grade, turn, t)[0]
                        grade = None
                        check()
                    elif turn["kind"] == "state":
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
                    elif (
                        turn["kind"] == "text"
                        and mode == "semantic"
                        and turn["has_image"]
                        and j.get("visual_requested")
                        and self.shared_model
                        and not self.vision
                        and self.judge_fn in (self.assess, cloud.judge)
                    ):
                        vision = self.image_api()
                        j["vision_model"] = vision["model"]
                        try:
                            v = usage.call(
                                "vision",
                                recheck.question_check,
                                f,
                                turn["prompt"] if len(j["turns"]) < p["turns"] else j["task"],
                                j["turns"][:-1],
                                cloud.assessment_turn(j["task"], turn, j["checks"]),
                                criterion,
                                vision,
                            )
                        except (RuntimeError, ValueError, OSError) as ex:
                            v = recheck.unsure(str(ex))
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
                                **({"draft": draft} if draft and len(j["turns"]) == 1 else {}),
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
                    also = [label for _, labels in request.siblings for label in labels]
                    if p.get("destination"):
                        a, v, journey = destinations.inspect(d, step, initial=a)
                    else:
                        a, v, journey = (
                            explorer.seek(a, step, also=also) if also else explorer.seek(a, step)
                        )
                    j["navigation"].append(journey)
                    if journey.get("withdrawals"):
                        j.setdefault("adaptations", []).append(
                            dict(step=i + 1, tool="withdraw", reason="发现旧路线失效，已撤销提示。")
                        )
                    if journey.get("replans") or journey.get("resampled_before_action"):
                        j.setdefault("adaptations", []).append(
                            dict(step=i + 1, tool="replan", reason="现场页面已变，已作废原路线并重新观察。")
                        )
                    if request.siblings and v["status"] == "pass":
                        for sibling, labels in request.siblings:
                            proof = navigator.additional_proof(journey, labels)
                            if proof:
                                proofs[sibling] = {**proof, "shared_from": len(j["navigation"])}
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
                    if (
                        op in checkpoints.OPS
                        and isinstance(d, Driver)
                        and d.link
                        and getattr(d, "fast_observe", False)
                    ):
                        if i not in inline:
                            end = i + 1
                            while end < len(p["steps"]) and p["steps"][end][0] in checkpoints.OPS:
                                end += 1
                            a, records = checkpoints.capture(d, a, p["steps"][i:end])
                            inline.update(enumerate(records, i))
                        record = inline.pop(i)
                        j.setdefault("control_evidence", []).append(record)
                        v = checkpoints.evaluate(record, step)
                    else:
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
                            recovery = foreground.confirm_main(d, j["task"], recovery)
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
                    decision = agenda.finish(v, proofs=proofs)
                    remaining = agenda.pending
                    trace["decision"] = decision
                    if decision == "stop":
                        j["halt"] = dict(
                            after=i + 1,
                            status=v["status"],
                            remaining_sends=sum(s[0] == "submit" for s in remaining),
                        )
                        break
                else:
                    agenda.finish()
            check()
            if j.get("parallel_grade"):
                return
            status = max(
                (v["status"] for v in j["checks"]), key=lambda v: {"pass": 0, "review": 1, "fail": 2}[v]
            )
            summary = " ".join(dict.fromkeys(v["reason"] for v in j["checks"] if v["status"] == status))
            if status == "pass" and len(j["checks"]) > 1 and not j["turns"]:
                summary = f"全部 {len(j['checks'])} 项界面检查通过。"
            j.update(status=status, reason=summary)
        except livefields.Unavailable as ex:
            # This exception is raised only from a verified, pre-input return.
            ok = bool(
                field_adapter
                and not j["turns"]
                and not field_adapter.used
                and field_adapter.visit.report.get("restored")
                and destinations.evaluate(field_adapter.visit.report, livefields.scope(j["plan"]))["status"]
                == "pass"
            )
            if not ok:
                j.update(status="error", reason="未能核实功能入口和返回过程。")
            else:
                j.update(
                    status="review",
                    reason=str(ex),
                    recovery=dict(ok=True, action="precondition", reason=str(ex), seconds=0),
                )
                j["checks"].append(
                    dict(status="review", criterion=j["task"], mode="precondition", reason=str(ex))
                )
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
                        j["events"].append("仅为本批次下一条保留 HDC 通道，将重新核对设备和界面。")
                    else:
                        if not clean:
                            j["events"].append("未能确认 HDC 测试会话已完全释放。")
                        add("释放连接", clock() - t)
                if ticket is not None:
                    ticket.close()
                if grade is not None:
                    grade.result()
                if meter:
                    j["sensing"] = meter.summary(j)
                elapsed = clock() - start
                add("总计", elapsed)
                sensing.record_elapsed(j, elapsed, time.time() - wall_start)
                if j["status"] not in ("pass", "fail", "review"):
                    j["events"].append(j["reason"])
                j["model_usage"] = usage.summary()
                report(j)
            finally:
                with self.lock:
                    self.active = None
