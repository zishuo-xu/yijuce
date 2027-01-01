"""Local REST client and JUnit reporter. Running a case never bypasses the service lock."""

import argparse
import json
import os
import pathlib
import re
import sys
import time
import urllib.error
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

import batches
import cloud
import intent
import materials
import reporting
from cases import as_run, normalize

CODES = {"pass": 0, "fail": 1, "review": 2, "error": 3, "stopped": 3}


def call(path, body=None):
    token_path = (
        pathlib.Path(
            os.getenv("XY_STATE_DIR", pathlib.Path.home() / "Library/Application Support/XiaoyiBench")
        )
        / "api-token"
    )
    base = "http://127.0.0.1:" + str(int(os.getenv("XY_PORT", "18763"))) + "/v1/"
    binary = isinstance(body, bytes)
    headers = {
        "Authorization": "Bearer " + token_path.read_text().strip(),
        "Content-Type": "application/octet-stream" if binary else "application/json",
    }
    req = urllib.request.Request(
        base + path, data=body if binary or body is None else json.dumps(body).encode(), headers=headers
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), cloud.NoRedirect())
    with opener.open(
        req,
        timeout=1200
        if path == "batches/preview"
        else 260
        if path.endswith("/recheck") or path == "check-model"
        else 65,
    ) as r:
        if path.endswith(".html"):
            return r.read()
        return json.load(r)


def export_html(resource, uid, path):
    if not re.fullmatch(batches.ID, uid) or resource not in ("batches", "runs"):
        raise ValueError("无效的报告编号。")
    raw = call(f"{resource}/{uid}/report.html")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as f:
        f.write(raw)


def junit(items, path):
    pairs = [(name, j) for name, j in items]

    def count(*states):
        return str(sum(1 for _, j in pairs if j["status"] in states))

    total = sum(j.get("timing", {}).get("总计", 0) for _, j in pairs)
    suite = ET.Element(
        "testsuite",
        name="HarmonyOS",
        tests=str(len(pairs)),
        time=f"{total:.3f}",
        failures=count("fail"),
        skipped=count("review", "skipped"),
        errors=count("error", "stopped"),
    )
    for name, j in pairs:
        case = ET.SubElement(
            suite,
            "testcase",
            classname="DeviceTest",
            name=name,
            time=str(j.get("timing", {}).get("总计", 0)),
        )
        tag = {
            "fail": "failure",
            "error": "error",
            "stopped": "error",
            "review": "skipped",
            "skipped": "skipped",
        }.get(j["status"])
        if tag:
            ET.SubElement(case, tag, message=j.get("reason", "缺少结论")[:500])
        ET.SubElement(case, "system-out").text = (
            "run_id=" + j.get("id", "") + "\n" + json.dumps(j.get("timing", {}), ensure_ascii=False)
        )
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    for elem in suite.iter():
        for k, v in elem.attrib.items():
            elem.set(k, re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", v))
    ET.indent(suite)
    ET.ElementTree(suite).write(path, encoding="utf-8", xml_declaration=True)


def execute(data, request_id, image=None, **session):
    req = as_run(data, dict(execute=True, request_id=request_id))
    req.update(session)
    if image:
        req.update(sample=call("samples", image.read_bytes())["sample"], auto_import=True)
    print("request_id = " + request_id, file=sys.stderr, flush=True)
    rid = call("runs", req)["id"]
    print("id = " + rid, file=sys.stderr, flush=True)
    while True:
        j = call("runs/" + rid)
        if j["status"] != "running":
            return j
        time.sleep(0.2)


def read_suite(path):
    raw = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".txt":
        data = dict(name=path.stem, cases=[x.strip() for x in raw.splitlines() if x.strip()])
    else:
        data = json.loads(raw)
        if isinstance(data, list):
            data = dict(name=path.stem, cases=data)
    # Runtime consent is never imported from a file.
    return batches.normalize(data)


def run_suite(spec, args, session):
    for case in spec["cases"]:
        if args.visual:
            case["visual"] = True
    if not args.execute:
        return call("batches/preview", spec)
    print("request_id = " + args.request_id, file=sys.stderr, flush=True)
    uid = call("batches", {**spec, **session, "execute": True, "request_id": args.request_id})["id"]
    print("batch_id = " + uid, file=sys.stderr, flush=True)
    while True:
        result = call("batches/" + uid)
        if result["status"] not in ("running", "planning"):
            break
        time.sleep(0.4)
    if args.junit:
        junit(
            [
                (item["name"], {**item, "timing": {"总计": item.get("stats", {}).get("total") or 0}})
                for item in result["items"]
            ],
            args.junit,
        )
    if args.html:
        export_html("batches", uid, args.html)
    if args.csv:
        args.csv.parent.mkdir(parents=True, exist_ok=True)
        args.csv.write_text(reporting.batch_csv(result["items"]), encoding="utf-8-sig")
    return result


def recheck_main(argv=None):
    parser = argparse.ArgumentParser(description="复验已保存的结果，不连接手机或重新发送。")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--run")
    group.add_argument("--batch")
    group.add_argument("--labeled", action="store_true", help="复验有独立标注的记录")
    parser.add_argument("--semantic", action="store_true", help="将文字证据发给已配置的文本模型")
    parser.add_argument("--visual", action="store_true", help="将语义修图样本交给已配置的视觉模型")
    parser.add_argument("--output", type=pathlib.Path)
    parser.add_argument(
        "--workers", type=int, default=3, choices=(1, 2, 3), help="并发复验数，默认 3，手机执行始终串行"
    )
    args = parser.parse_args(argv)
    try:
        refs = {r["id"]: r for r in call("references")}
        if args.batch:
            if not re.fullmatch(batches.ID, args.batch):
                raise ValueError("批次编号无效。")
            items = call("batches/" + args.batch)["items"]
            ids = [r["id"] for r in items if r.get("id")]
        elif args.labeled:
            ids = [i for i, r in refs.items() if r["label"] in ("pass", "fail")]
        else:
            ids = [args.run]
        if not ids:
            raise ValueError("没有可复验的记录。")
        if not all(re.fullmatch(batches.ID, uid) for uid in ids):
            raise ValueError("记录编号无效。")
        if args.output and args.output.exists():
            raise ValueError("输出已存在，请使用新的文件名。")
        started = time.monotonic()

        def check(uid):
            item = call("runs/" + uid + "/recheck", dict(semantic=args.semantic, visual=args.visual))
            return {**refs.get(uid, {}), **item, "id": uid}

        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            results = list(pool.map(check, ids))

        def compare(field):
            return reporting.score((r.get(field, "review"), r.get("label")) for r in results)

        report = dict(
            items=results,
            original=compare("original"),
            rechecked=compare("status"),
            seconds=round(time.monotonic() - started, 3),
            workers=args.workers,
        )
        out = json.dumps(report, ensure_ascii=False, indent=2)
        if args.output:
            args.output.parent.mkdir(exist_ok=True, parents=True)
            with args.output.open("x", encoding="utf-8") as dest:
                dest.write(out + "\n")
        print(out)
        return max(CODES.get(j["status"], 3) for j in results)
    except urllib.error.HTTPError as e:
        print(e.read().decode(errors="replace"), file=sys.stderr)
        return 3
    except (OSError, KeyError, ValueError) as e:
        print("无法完成复验。", e, file=sys.stderr)
        return 3


def main(argv=None):
    parser = argparse.ArgumentParser(description="一句测 · 预览自然语言计划，或在已授权手机执行。")
    parser.add_argument("task", nargs="?")
    parser.add_argument("--execute", action="store_true", help="操作手机，发送给小艺可能消耗积分")
    parser.add_argument(
        "--case",
        dest="cases",
        type=pathlib.Path,
        action="append",
        help="从 JSON 文件读取测试目标，可重复传入",
    )
    parser.add_argument("--image", type=pathlib.Path, help="用本地图片作为样图，若未入库将尝试自动导入")
    parser.add_argument(
        "--document",
        type=pathlib.Path,
        help="本次向小艺提交一份单页 Word 测试文档，识别在本机进行，文字交给所选模型核对",
    )
    parser.add_argument("--visual", action="store_true")
    parser.add_argument("--request-id", default=uuid.uuid4().hex)
    parser.add_argument(
        "--brief", action="store_true", help="单条预览显示计划编号与操作影响，执行返回证据摘要"
    )
    parser.add_argument("--plan-id", help="仅执行同一工作台已预览的单条计划，过期则停止")
    parser.add_argument("--junit", type=pathlib.Path, help="输出 JUnit XML 报告")
    parser.add_argument(
        "--independent", action="store_true", help="仅运行通过预检的独立目标，保留未启动项和拒绝原因"
    )
    parser.add_argument("--suite", type=pathlib.Path, help="一组目标，支持 JSON 或每行一条的 TXT")
    parser.add_argument("--csv", type=pathlib.Path, help="导出批量测试明细")
    parser.add_argument("--html", type=pathlib.Path, help="导出单条或批次离线 HTML，目标文件须不存在")
    parser.add_argument("--clear-context", action="store_true", help="每条用例开始前调用小艺清除上下文")
    parser.add_argument(
        "--delete-history", action="store_true", help="每条用例开始前删除小艺对话记录，可能不可恢复"
    )
    parser.add_argument(
        "--confirm-delete-history", action="store_true", help="确认本次真实删除，不能从用例文件继承"
    )
    args = parser.parse_args(argv)
    if args.html and (not args.execute or args.html.exists() or args.html.is_symlink()):
        parser.error("--html 需要 --execute 和一个未使用的报告文件名。")
    if args.html and any(
        other and other.resolve() == args.html.resolve() for other in (args.csv, args.junit)
    ):
        parser.error("请为每种格式选择独立的输出文件。")
    if (args.brief or args.plan_id is not None) and (args.suite or args.cases and len(args.cases) > 1):
        parser.error("--brief 和 --plan-id 仅适用于单条测试。")
    if args.plan_id is not None and (not args.execute or not re.fullmatch("p1_[a-f0-9]{64}", args.plan_id)):
        parser.error("--plan-id 需要有效的预览编号和 --execute。")
    if args.document and (args.image or args.visual or args.clear_context or args.delete_history):
        parser.error("--document 不能和样图、视觉上传或清理会话混用。")
    if args.independent and not (args.suite or args.cases and len(args.cases) > 1):
        parser.error("--independent 仅用于独立的批量任务。")
    if args.suite and args.image:
        parser.error("批量任务请在各用例中选择样图。")
    if args.csv and (not args.execute or not (args.suite or args.cases and len(args.cases) > 1)):
        parser.error("--csv 只适用于真机批量执行。")
    if args.execute and args.delete_history != args.confirm_delete_history:
        parser.error("删除历史须在本次执行显式提供 --delete-history 和 --confirm-delete-history。")
    session = {
        k: True for k in ("clear_context", "delete_history", "confirm_delete_history") if getattr(args, k)
    }
    if sum(bool(k) for k in (args.task, args.cases, args.suite)) != 1:
        parser.error("请提供一句测试目标，或用 --case 指定一个或多个 JSON 文件。")
    if args.junit and not args.execute:
        parser.error("--junit 仅适用于 --execute。")
    if args.cases and len(args.cases) > 1 and args.image:
        parser.error("多用例请在各自 JSON 中设置样图。")

    def show(j):
        print(json.dumps(j, ensure_ascii=False, indent=2), flush=True)

    results = []
    try:
        if args.document:
            value = materials.encode(args.document)
            if args.execute:
                session["document"] = value
        if args.suite or (args.cases and len(args.cases) > 1):
            spec = (
                read_suite(args.suite)
                if args.suite
                else batches.normalize(
                    dict(cases=[json.loads(p.read_text(encoding="utf-8-sig")) for p in args.cases])
                )
            )
            if args.independent:
                spec["independent"] = True
            result = run_suite(spec, args, session)
            show(result)
            return CODES.get(result.get("status", "pass"), 3)
        testcases = (
            [normalize(json.loads(p.read_text(encoding="utf-8"))) for p in args.cases]
            if args.cases
            else [normalize({"task": args.task})]
        )
        for i, case in enumerate(testcases):
            if args.visual:
                case["visual"] = True
            if not args.execute:
                results.append(
                    (
                        case["name"],
                        call(
                            "plan/usage" if args.brief else "plan",
                            {k: case[k] for k in ("task", "inputs", "demonstration") if k in case},
                        ),
                    )
                )
                continue
            key = args.request_id if len(testcases) == 1 else f"{args.request_id}-{i + 1}"
            if args.plan_id is not None:
                session["plan_id"] = args.plan_id
            j = execute(case, key, args.image, **session)
            results.append((case["name"], j))
            if j["status"] in ("stopped", "error"):
                break
        display = [intent.summarize(j) if args.brief and args.execute else j for _, j in results]
        show(display[0] if len(testcases) == 1 else display)
        if args.html:
            export_html("runs", results[0][1]["id"], args.html)
        if args.junit:
            junit(results, args.junit)
        return max(CODES.get(j.get("status", "pass"), 3) for _, j in results)
    except urllib.error.HTTPError as ex:
        print(ex.read().decode(errors="replace"), file=sys.stderr)
        return 3
    except (OSError, ValueError, KeyError) as ex:
        print("无法连接工作台或读取用例，请检查服务与文件。", ex, file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        print("客户端已退出。若已发起真机测试，请在工作台检查状态，勿重复提交。", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
