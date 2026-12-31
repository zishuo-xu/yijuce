"""A short-lived screenshot socket never authorizes a gesture or a second exposure."""

import io
import json
import unittest
from unittest.mock import Mock, patch

from PIL import Image
from test_sensing import live_driver


class Fake:
    def __init__(self, blobs):
        self.blobs = list(blobs)
        self.sent = []
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.closed = True

    def sendall(self, payload):
        self.sent.append(json.loads(payload))

    def settimeout(self, x):
        assert 0 < x <= 2

    def setsockopt(self, *a):
        pass

    def recv(self, n):
        return self.blobs.pop(0) if self.blobs else b""


def packet(value, t):
    return json.dumps({"result": value, "pts": t}, separators=(",", ":")).encode() + b"\n"


def jpeg():
    file = io.BytesIO()
    Image.new("RGB", (240, 400), "blue").save(file, "JPEG", quality=80)
    return file.getvalue()


class Frame(unittest.TestCase):
    def read(self, blobs, size=(480, 800), method="ok"):
        import singleframe

        stream = Fake(blobs)
        with patch("socket.create_connection", return_value=stream) as con:
            try:
                result = singleframe.read("tcp:9981", size)
            finally:
                self.assertTrue(stream.closed)
                self.assertEqual(con.call_args.args[0], ("127.0.0.1", 9981))
                self.assertEqual(
                    [x["params"]["api"] for x in stream.sent], ["startCaptureScreen", "stopCaptureScreen"]
                )
        return result

    def test_fragmented_transfer_and_extra_frame_discard(self):
        data = jpeg()
        for extra in [b"", data + b"\n"]:
            start = packet(True, 110)
            im = self.read(
                [start[:4], start[4:] + data[:1], data[1:-1], data[-1:] + b"\n" + extra, packet(True, 132)]
            )
            self.assertEqual(im.size, (480, 800))
            self.assertGreater(im.getpixel((34, 55))[2], 219)

    def test_rejects_missing_stop_corrupt_image_wrong_scale_and_old_clock(self):
        import singleframe

        p = packet(True, 101)
        stop = packet(True, 128)
        for data, size in [
            ([p, jpeg(), packet(True, 47)], (480, 800)),
            ([p, jpeg()], (480, 800)),
            ([p, jpeg(), packet(False, 120)], (480, 800)),
            ([p, jpeg(), stop], (800, 480)),
            ([p, b"\xff\xd8unreadable\xff\xd9", stop], (480, 800)),
            ([p, jpeg(), stop], (2400, 4000)),
            ([p, jpeg()[:145], b"", stop], (480, 800)),
        ]:
            with (
                self.subTest(size=size, n=len(data)),
                self.assertRaises((OSError, RuntimeError, ValueError, EOFError)),
            ):
                self.read(data, size)
        for addr in ("-1", "tcp:0", "any:8123", "example.com:99", "tcp:65536"):
            with patch("socket.create_connection") as con, self.assertRaises(ValueError):
                try:
                    singleframe.read(addr, (480, 800))
                finally:
                    con.assert_not_called()

    def test_new_exposure_per_call_with_independent_after_check(self):
        import singleframe

        d = live_driver()
        d.link.port = "tcp:5566"
        d.link.act.return_value = {"x": 480, "y": 800, "displayId": 0}
        d._read_preview = Mock(side_effect=AssertionError)
        d.link.stats = {}
        reads = []

        def snap(*args):
            reads.append("still")
            return Image.new("RGB", (480, 800))

        def after():
            reads.append("tree")
            return 1

        with patch.object(singleframe, "read", side_effect=snap):
            for _ in range(2):
                self.assertEqual(d.checked_capture(lambda im: im.size, after), ((480, 800), 1))
        self.assertEqual(reads, ["still", "tree"] * 2)
        self.assertEqual(len(d.link.stats["singleFrame"]), 2)

    def test_fails_closed_after_ambiguous_stop(self):
        import singleframe

        d = live_driver()
        d.link.port = "tcp:5566"
        d.link.act.return_value = {"x": 480, "y": 800, "displayId": 0}
        d._read_preview = Mock(side_effect=AssertionError)
        with patch.object(singleframe, "read", side_effect=singleframe.StopError()):
            with self.assertRaises(singleframe.StopError):
                d.checked_capture(lambda im: im.size, lambda: True)
        d._read_preview.assert_not_called()

    def test_local_analysis_failure_never_requests_another_picture(self):
        import singleframe

        d = live_driver()
        d.link.port = "tcp:5566"
        d.link.act.return_value = {"x": 480, "y": 800, "displayId": 0}
        d._read_preview = Mock(side_effect=AssertionError)
        with patch.object(singleframe, "read", return_value=Image.new("RGB", (480, 800))) as shot:
            with self.assertRaises(RuntimeError):
                d.checked_capture(Mock(side_effect=RuntimeError("bad OCR")), lambda: True)
            shot.assert_called_once()
            d._read_preview.assert_not_called()


class CaptureTermination(unittest.TestCase):
    def test_uncertain_stop_escapes_local_review_paths(self):
        from test_reply_motion import run
        from test_screen_reader import FusedLab, fresh, home, search

        import singleframe

        lab = FusedLab(
            {"home": home(["出行指南"]), "page": fresh(["航次", "舱位"])},
            {("home", "出行指南"): "page"},
            [],
        )
        with patch("screenreader.checked_capture", side_effect=singleframe.StopError("no ack")):
            with self.assertRaises(singleframe.StopError):
                run([], [])
            with self.assertRaises(singleframe.StopError):
                search(lab, ["航次", "舱位"], strict=True)
