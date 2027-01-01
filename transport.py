"""Keep a few idle HTTP/1.1 connections for a single, pinned subscription endpoint.

urllib still chooses the system proxy and handles response status and redirects.
No request is retried, even after the other end closes an idle connection.
"""

from __future__ import annotations

import atexit
import http.client
import io
import os
import select
import threading
import time
import urllib.error
import urllib.request
import urllib.response

ENDPOINT = "https://opencode.ai/inference/go/v1/chat/completions"
MAX_BODY = 2_000_000


def _quiet(connection):
    sock = connection.sock
    if not sock:
        return False
    try:
        if sock.pending():
            return False
        readable, _, errors = select.select([sock], [], [sock], 0)
        return not (readable or errors)
    except (OSError, ValueError, AttributeError):
        return False


class Idle:
    """Bounded, exclusive leases. Hold no credentials or request/response bodies."""

    def __init__(self, limit=6, ttl=16):
        self.limit, self.ttl = limit, ttl
        self.lock = threading.Lock()
        self.slots = []

    def put(self, key, conn):
        if not conn.sock:
            conn.close()
            return
        with self.lock:
            self.slots.append((key, conn, time.monotonic(), time.time(), os.getpid()))
            if len(self.slots) > self.limit:
                self.slots.pop(0)[1].close()

    def take(self, key):
        with self.lock:
            while self.slots:
                saved, conn, since, wall, pid = self.slots.pop()
                elapsed = time.monotonic() - since
                if (
                    pid == os.getpid()
                    and saved == key
                    and 0 <= elapsed < self.ttl
                    and abs(time.time() - wall - elapsed) < 1
                    and _quiet(conn)
                ):
                    return conn
                conn.close()
        return None

    def close(self):
        with self.lock:
            while self.slots:
                self.slots.pop()[1].close()


_pool = Idle()
atexit.register(_pool.close)


class KeepAlive(urllib.request.HTTPSHandler):
    """One exact HTTPS origin. Authenticated proxies use the standard handler."""

    def __init__(self, pool=_pool):
        super().__init__()
        self.pool = pool

    def _open_connection(self, req, key, tunnel):
        """Recover a stalled handshake only before handing any application bytes to HTTP."""
        req.connect_recovered = False
        started = time.monotonic()
        deadline = started + req.timeout
        for attempt in range(2):
            available = deadline - time.monotonic()
            if available <= 0:
                raise TimeoutError
            conn = self.pool.take(key)
            req.connection_reused = conn is not None
            if conn is not None:
                return conn, available
            # A peer from the same cold plan may become idle as we connect.
            # The initial dial contains no path, model input or credentials.
            limit = min(2.5, available) if not attempt else available
            conn = http.client.HTTPSConnection(req.host, timeout=limit, context=self._context)
            try:
                if tunnel:
                    conn.set_tunnel(tunnel)
                conn.connect()
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not conn.sock:
                    raise TimeoutError
                return conn, remaining
            except TimeoutError:
                conn.close()
                if attempt or req.timeout <= 2.5 or deadline - time.monotonic() < 0.25:
                    raise
                req.connect_recovered = True
            except BaseException:
                conn.close()
                raise
        raise TimeoutError

    def https_open(self, req):
        name = "opencode.ai"
        tunnel = getattr(req, "_tunnel_host", None)
        if (
            req.get_full_url() != ENDPOINT
            or req.get_method() != "POST"
            or req.type != "https"
            or req.selector != "/inference/go/v1/chat/completions"
            or not isinstance(req.data, bytes)
            or not req.host
            or (tunnel or req.host) != name
            or req.get_header("Host") != name
            or req.has_header("Proxy-authorization")
            or req.has_header("Transfer-encoding")
        ):
            return super().https_open(req)
        key = (req.host, tunnel)
        conn = None
        done = False
        try:
            conn, remaining = self._open_connection(req, key, tunnel)
            conn.timeout = remaining
            conn.sock.settimeout(remaining)
            headers = {k.title(): v for k, v in req.header_items()}
            headers["Connection"] = "keep-alive"
            conn.request("POST", req.selector, req.data, headers)
            with conn.getresponse() as src:
                body = src.read(MAX_BODY + 1)
                if len(body) > MAX_BODY or src.length or not src.isclosed():
                    raise urllib.error.URLError("模型响应不完整或超出大小上限。")
                result = urllib.response.addinfourl(io.BytesIO(body), src.headers, ENDPOINT, src.status)
                result.msg = src.reason
                if src.status == 200 and not src.will_close and conn.sock:
                    self.pool.put(key, conn)
                    done = True
                return result
        except http.client.HTTPException as exc:
            raise urllib.error.URLError("模型连接在完成响应前结束，未重发。") from exc
        finally:
            if conn is not None and not done:
                conn.close()


def handlers(no_redirect, go):
    if go and os.getenv("XY_DISABLE_HTTP_REUSE") != "1":
        return (no_redirect, KeepAlive())
    return (no_redirect,)
