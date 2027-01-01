"""Hermetic HTTP reuse and routing checks with simulated TLS sockets."""

import http.client
import os
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cloud
import transport as t


def response(code=200, data=b"{}", *, close=False, left=0, complete=True):
    return nullcontext(
        SimpleNamespace(
            status=code,
            reason="Reply",
            headers={},
            length=left,
            will_close=close,
            isclosed=lambda: complete,
            read=Mock(return_value=data),
        )
    )


def request(tunnel=None):
    r = urllib.request.Request(
        t.ENDPOINT,
        data=b'{"example":true}',
        headers={"Host": "opencode.ai", "Authorization": "Bearer test"},
    )
    r.timeout = 25
    if tunnel:
        r.set_proxy(tunnel, "http")
    return r


class Pool(unittest.TestCase):
    def setUp(self):
        self.pool = t.Idle()
        self.addCleanup(self.pool.close)
        self.client = t.KeepAlive(self.pool)
        self.dial = Mock()
        self.connected = []

        def connect(*args, **kwargs):
            conn = Mock()
            conn.sock.pending.return_value = 0
            self.connected.append(conn)
            conn.getresponse.side_effect = [response() for _ in range(6)]
            return conn

        self.dial.side_effect = connect
        self.enterContextCompat(patch("transport.http.client.HTTPSConnection", self.dial))
        self.select = self.enterContextCompat(patch("transport.select.select", return_value=([], [], [])))

    def enterContextCompat(self, ctx):
        result = ctx.start()
        self.addCleanup(ctx.stop)
        return result

    def send(self, req):
        with self.client.https_open(req) as r:
            self.assertEqual(r.code, 200)
            self.assertEqual(r.read(), b"{}")
        return req.connection_reused

    def test_direct_connect_and_tunnel_are_distinct_and_follow_system_routes(self):
        peer = "127.0.0.1:8801"
        for endpoint, reused in [(None, False), (None, True), (peer, False), (peer, True), (None, False)]:
            self.assertEqual(self.send(request(endpoint)), reused)
        self.assertEqual(self.dial.call_count, 3)
        c = self.connected[1]
        c.set_tunnel.assert_called_once_with("opencode.ai")
        self.assertEqual(c.request.call_args.args[:2], ("POST", "/inference/go/v1/chat/completions"))
        self.assertNotIn("Proxy-Authorization", c.request.call_args.args[-1])
        self.assertNotIn("Bearer", str(self.pool.slots))

    def test_idle_expiry_clock_gap_pending_data_and_close_prevent_reuse(self):
        for mode in ("age", "gap", "close", "pending", "pid", "stale"):
            with self.subTest(mode=mode):
                self.pool.close()
                self.select.return_value = ([], [], [])
                self.send(request())
                conn = self.connected[-1]
                key, _, stamp, wall, pid = self.pool.slots[-1]
                if mode == "age":
                    stamp -= 19
                    wall -= 19
                if mode == "gap":
                    wall -= 3
                if mode == "close":
                    conn.sock = None
                if mode == "pid":
                    pid += 1
                if mode == "pending":
                    conn.sock.pending.return_value = 1
                if mode == "stale":
                    self.select.return_value = ([1], [], [])
                self.pool.slots[-1] = (key, conn, stamp, wall, pid)
                self.assertFalse(self.send(request()))
                conn.close.assert_called_once()

    def test_errors_do_not_redial_or_resubmit(self):
        for err in (OSError("broken"), http.client.RemoteDisconnected(), http.client.BadStatusLine("bad")):
            self.send(request())
            conn = self.connected[-1]
            conn.request.side_effect = err
            before = len(self.connected)
            with self.assertRaises((OSError, urllib.error.URLError)):
                self.send(request())
            self.assertFalse(self.pool.slots)
            self.assertEqual(conn.request.call_count, 2)
            self.assertEqual(len(self.connected), before)

    def test_incomplete_or_oversized_body_cannot_poison_another_exchange(self):
        for obj in (response(left=1), response(complete=False), response(data=b"x" * (t.MAX_BODY + 1))):
            self.send(request())
            self.connected[-1].getresponse.side_effect = [obj]
            with self.assertRaises(urllib.error.URLError):
                self.send(request())
            self.assertFalse(self.pool.slots)

    def test_error_or_close_forces_retirement_and_status_is_propagated(self):
        for code in (301, 401, 429, 500, 200):
            self.send(request())
            self.connected[-1].getresponse.side_effect = [response(code, close=code == 200)]
            with self.client.https_open(request()) as r:
                self.assertEqual(r.status, code)
            self.assertFalse(self.pool.slots)

    def test_no_shared_client_credential_or_authenticated_proxy(self):
        standard = cloud.NoRedirect()
        self.assertEqual(t.handlers(standard, False), (standard,))
        with patch.dict(os.environ, XY_DISABLE_HTTP_REUSE="1"):
            self.assertEqual(t.handlers(standard, True), (standard,))
        authenticated = request("127.0.0.1:8001")
        authenticated.add_header("Proxy-Authorization", "Basic test")
        with patch("urllib.request.HTTPSHandler.https_open") as direct:
            self.client.https_open(authenticated)
            self.client.https_open(urllib.request.Request("https://example.invalid/"))
            self.assertEqual(direct.call_count, 2)
        self.assertFalse(self.connected)

    def test_bounded_pool_exclusive_leases(self):
        p = t.Idle(limit=2)
        self.addCleanup(p.close)
        for _ in range(3):
            p.put("key", self.dial())
        self.assertEqual(len(p.slots), 2)
        self.connected[0].close.assert_called_once()
        barrier = threading.Barrier(3)
        received = []

        def acquire():
            barrier.wait(2)
            received.append(p.take("key"))

        threads = [threading.Thread(target=acquire) for _ in range(3)]
        for v in threads:
            v.start()
        for v in threads:
            v.join(3)
        self.assertEqual(set(received), {*self.connected[1:], None})


class TimedConnect(unittest.TestCase):
    def setUp(self):
        self.idle = t.Idle()
        self.addCleanup(self.idle.close)
        self.client = t.KeepAlive(self.idle)

    def test_slow_handshake_can_use_a_peer_without_a_second_post(self):
        slow, peer = Mock(), Mock()
        peer.sock.pending.return_value = 0
        peer.getresponse.return_value = response()

        def stalled():
            self.idle.put(("opencode.ai", None), peer)
            raise TimeoutError()

        slow.connect.side_effect = stalled
        r = request()
        with (
            patch("transport.http.client.HTTPSConnection", return_value=slow) as dial,
            patch("transport.select.select", return_value=([], [], [])),
        ):
            with self.client.https_open(r) as result:
                self.assertEqual(result.read(), b"{}")
            self.assertTrue(r.connection_reused)
            self.assertEqual(dial.call_count, 1)
            self.assertTrue(r.connect_recovered)
            slow.close.assert_called_once()
            slow.request.assert_not_called()
            peer.request.assert_called_once()

    def test_cold_retry_precedes_authentication_and_obeys_proxy(self):
        first, last = Mock(), Mock()
        first.connect.side_effect = TimeoutError()
        last.getresponse.return_value = response()
        r = request("localhost:2040")
        with patch("transport.http.client.HTTPSConnection", side_effect=[first, last]) as dial:
            with self.client.https_open(r) as result:
                self.assertEqual(result.code, 200)
            self.assertLess(dial.call_args_list[0].kwargs["timeout"], r.timeout)
            self.assertEqual(dial.call_count, 2)
            for conn in (first, last):
                conn.connect.assert_called_once()
                conn.set_tunnel.assert_called_once_with("opencode.ai")
            first.request.assert_not_called()
            last.request.assert_called_once()
            self.assertTrue(r.connect_recovered)

    def test_no_reconnect_after_any_post_or_certificate_error(self):
        import ssl

        for step, fault in (
            ("connect", ssl.SSLCertVerificationError("bad")),
            ("request", TimeoutError()),
            ("getresponse", TimeoutError()),
        ):
            c = Mock()
            getattr(c, step).side_effect = fault
            with (
                self.subTest(step=step),
                patch("transport.http.client.HTTPSConnection", return_value=c) as dial,
                self.assertRaises(type(fault)),
            ):
                self.client.https_open(request())
            self.assertEqual(dial.call_count, 1)
            self.assertLessEqual(c.request.call_count, 1)
            c.close.assert_called_once()

    def test_timeout_budget_is_bounded(self):
        for timeout, count in [(1, 1), (28, 2)]:
            r = request()
            r.timeout = timeout
            first, second = Mock(), Mock()
            for c in first, second:
                c.connect.side_effect = TimeoutError()
            with (
                patch("transport.http.client.HTTPSConnection", side_effect=[first, second]) as dial,
                self.assertRaises(TimeoutError),
            ):
                self.client.https_open(r)
            self.assertEqual(dial.call_count, count)
            first.request.assert_not_called()
            second.request.assert_not_called()
