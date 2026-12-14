"""Shared test helpers for in-memory DBs, executable stubs, and loopback HTTP servers."""
from __future__ import annotations

import http.client
import json
import sqlite3
import stat
import threading
from pathlib import Path

from scraper import db


def make_memory_db(*, init_schema: bool = True, wrapped: bool = False):
    """Return an in-memory SQLite DB with Row factory (and schema initialized by default)."""
    raw = sqlite3.connect(":memory:")
    raw.row_factory = sqlite3.Row
    conn = db._Conn(raw, "sqlite")
    if init_schema:
        db.init_schema(conn)
    return conn if wrapped else raw


def write_executable(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


class LiveServerMixin:
    """Mixin for unittest.TestCase spinning up a loopback HTTP server on an ephemeral port."""

    def start_server(self, server_cls, handler_cls, host: str = "127.0.0.1"):
        self.httpd = server_cls((host, 0), handler_cls)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self._stop_server)
        return self.httpd, self.port

    def _stop_server(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def http_request(
        self,
        method: str,
        path: str,
        body=None,
        headers: dict | None = None,
        *,
        host: str = "127.0.0.1",
        timeout: float = 5,
    ):
        conn = http.client.HTTPConnection(host, self.port, timeout=timeout)
        if body is None or isinstance(body, (bytes, bytearray)):
            data = body
        else:
            data = json.dumps(body).encode("utf-8")
        conn.request(method, path, body=data, headers=headers or {})
        resp = conn.getresponse()
        raw = resp.read()
        conn.close()
        try:
            return resp.status, json.loads(raw)
        except ValueError:
            return resp.status, raw
