import json
import pathlib
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from PIL import Image, ImageOps

import cloud
import device
import engine
import quality
import server

SAMPLE = "fixture.png"
# A deterministic, asymmetric color chart. No phone data, credentials or network.
REF = Image.new("RGB", (608, 607), (15, 120, 162))
REF.paste((255, 220, 20), (20, 55, 242, 480))
REF.paste((139, 10, 14), (384, 80, 537, 554))
REF.paste((19, 47, 89), (63, 182, 285, 266))
OUT = ImageOps.grayscale(REF).convert("RGB")
TASK = "把照片转为黑白"
P = cloud.validate(
    {
        "steps": [
            ["open", "小艺"],
            ["attach"],
            ["type", TASK],
            ["submit", "image"],
            ["verify", "gray", "黑白"],
        ]
    },
    TASK,
)


def node(id="", t="", ty="Text", b=(2, 2, 60, 60), **kw):
    return dict(id=id, text=t, b=list(b), type=ty, **kw)


def response():
    return [
        node("human_text_card.build.text-uuid", TASK),
        node(t="已完成"),
        node("ImageKnifePro_4540", ty="Image", b=(0, 0, 608, 607)),
        node(t="共生成1张图片，实际消耗2积分"),
    ]


class Replay(device.Driver):
    def __init__(self, log, check):
        self.log = log
        self.check = check
        self.step = 0

    def click(self, b):
        self.step += 1

    def ui(self, *args):
        if args[0] != "inputText" or args[-1] not in (TASK, "'" + TASK + "'"):
            raise AssertionError(args)
        self.step += 1

    def screen(self):
        return REF.resize((243, 243)) if self.step < 6 else OUT

    def page(self):
        self.check()
        common = [node(bundleName=device.APP), node("id_text_input", TASK if self.step == 5 else "")]
        if self.step == 0:
            return common + [node("KeyBoard_plus_circle")]
        if self.step == 1:
            return common + [node("plus.sub_item.text", "照片")]
        if self.step in (2, 3):
            return common + [
                node(t="所有照片"),
                node("file://media/Photo/1/" + SAMPLE + "?time", ty="CachedImage", b=(0, 0, 300, 300)),
                node("Selector_0", ty="Checkbox", checked="true" if self.step == 3 else "false"),
                node(t="完成"),
            ]
        if self.step in (4, 5):
            return common + [
                node("summary_cell_image", b=(0, 0, 243, 243)),
                node("KeyBoard_arrow_up_circle"),
                node("send_hot_area"),
            ]
        if self.step == 6:
            return common + response()
        raise AssertionError("重复提交")


class Mock(BaseHTTPRequestHandler):
    calls = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        o = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        v = o["messages"][1]["content"]
        Mock.calls.append((self.path, self.headers.get("Authorization"), v))
        ret = P if isinstance(v, str) else {"status": "pass", "reason": "图片已去色，车轮与花篮可见。"}
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"choices": [{"message": {"content": json.dumps(ret)}}]}).encode())


class Tests(unittest.TestCase):
    def test_recent_recovery(self):
        from unittest.mock import Mock

        d = Replay(lambda s: None, lambda: None)
        recent = [node("SCBScenePanelCanvas"), node("RecentClearAllView_Stack_deleteFull")]
        desktop = [node("AppIcon_Image_com.huawei.hmos.vassistant.launcherVoiceAbility", ty="Image")]
        chat = [node(bundleName=device.APP), node("id_text_input")]
        d.page = Mock(side_effect=[recent, desktop, chat])
        d.ui = Mock()
        d.click = Mock()
        with patch("device.time.sleep"):
            self.assertEqual(d.chat(), chat)
        d.ui.assert_called_once_with("keyEvent", "Back")
        d.click.assert_called_once_with(desktop[0]["b"])

    def test_mirror(self):
        self.assertEqual(quality.analyze(REF, REF, "flip")["status"], "fail")
        self.assertEqual(
            quality.analyze(REF, REF.transpose(Image.Transpose.FLIP_LEFT_RIGHT), "flip")["status"], "pass"
        )

    def test_quality(self):
        self.assertEqual(quality.analyze(REF, OUT, "gray")["status"], "pass")
        self.assertEqual(quality.analyze(REF, REF, "gray")["status"], "fail")
        self.assertEqual(quality.analyze(REF, OUT, "review")["status"], "review")
        self.assertEqual(quality.analyze(REF, Image.new("RGB", (500, 500)), "gray")["status"], "review")

    def test_old(self):
        self.assertIsNone(device.result_node(response(), TASK, {"ImageKnifePro_4540"}))
        self.assertIsNone(device.result_node(response(), TASK, {"human_text_card.build.text-uuid"}))
        self.assertIsNone(device.result_node(response(), "其他指令", set()))

    def test_guard(self):
        with self.assertRaises(RuntimeError):
            device.match_photo([node("file://wrong.png", ty="CachedImage")], SAMPLE)
        with self.assertRaises(ValueError):
            engine.valid("../x.png")
        with self.assertRaises(ValueError):
            cloud.adapter("http://example.com/v1", "test", "")
        with self.assertRaises(ValueError):
            engine.Runner().start({"task": TASK})

    def test_replay_api(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(engine, "REPORTS", pathlib.Path(tmp)),
            patch.object(server, "REPORTS", pathlib.Path(tmp)),
            patch.object(engine, "Driver", Replay),
            patch.object(server, "runner", engine.Runner()),
        ):
            Mock.calls.clear()
            sample_dir = pathlib.Path(tmp) / "samples"
            sample_dir.mkdir()
            REF.save(sample_dir / SAMPLE)
            for mod in [engine, server]:
                samples_patch = patch.object(mod, "SAMPLES", sample_dir)
                samples_patch.start()
                self.addCleanup(samples_patch.stop)
            fake = HTTPServer(("127.0.0.1", 0), Mock)
            web = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
            for s in [fake, web]:
                threading.Thread(target=s.serve_forever, daemon=True).start()
                self.addCleanup(s.server_close)
                self.addCleanup(s.shutdown)

            def call(path, body=None, key=True):
                req = Request(
                    "http://127.0.0.1:%d/v1/" % web.server_port + path,
                    data=json.dumps(body).encode() if body is not None else None,
                    headers={
                        "Host": f"127.0.0.1:{server.PORT}",
                        "Authorization": "Bearer " + server.TOKEN if key else "",
                    },
                )
                with urlopen(req, timeout=5) as res:
                    return json.load(res)

            with self.assertRaises(HTTPError) as error:
                call("state", key=False)
            self.assertEqual(error.exception.code, 401)
            error.exception.close()
            conf = dict(
                url="http://127.0.0.1:%d/v1" % fake.server_port, model="custom", key="test-sentinel"
            )
            call("config", {"planner": conf, "vision": conf})
            self.assertEqual(call("plan", {"task": TASK}), P)
            body = {"task": TASK, "visual": True, "request_id": "test-0001", "execute": True}
            rid = call("runs", body)["id"]
            self.assertEqual(rid, call("runs", body)["id"])
            for _ in range(100):
                j = call("runs/" + rid)
                if j["status"] != "running":
                    break
                time.sleep(0.05)
            self.assertEqual(j["status"], "pass", j)
            self.assertEqual(j["cost"], "实际消耗2积分")
            self.assertEqual(rid, call("runs", body)["id"])
            self.assertEqual(len(Mock.calls), 2)
            self.assertTrue(
                all(v[0] == "/v1/chat/completions" and v[1] == "Bearer test-sentinel" for v in Mock.calls)
            )
            self.assertEqual(len(Mock.calls[-1][-1]), 3)
            page = (pathlib.Path(tmp) / rid / "report.html").read_text()
            self.assertNotIn("test-sentinel", page)
            self.assertIn("data:image/png", page)


if __name__ == "__main__":
    unittest.main()
