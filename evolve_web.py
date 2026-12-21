#!/usr/bin/env python3
"""Read-only local web UI for Evolve (loopback by default).

Run via `evolve web` or directly: `python3 evolve_web.py --port 8791`.
Only GET requests are served; no endpoint mutates the store or files.
"""
from __future__ import annotations

import json
import os
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import evolve as ev

WEB_DIR = Path(__file__).resolve().parent / "web"
INDEX_FILE = WEB_DIR / "index.html"
MAX_LIMIT = 500


def _cwd_from(qs: dict[str, list[str]], default_cwd: str) -> str:
    raw = (qs.get("cwd") or [default_cwd])[0]
    return os.path.realpath(os.path.abspath(raw or default_cwd))


def _limit_from(qs: dict[str, list[str]], default: int = 100) -> int:
    try:
        n = int((qs.get("limit") or [str(default)])[0])
    except Exception:
        n = default
    return max(1, min(MAX_LIMIT, n))


def _table_counts(conn) -> dict[str, int]:
    tables = ("sessions", "session_snapshots", "decisions", "events", "telemetry",
              "feedback", "lessons", "lesson_evidence", "sync_operations")
    out: dict[str, int] = {}
    for t in tables:
        try:
            out[t] = int(conn.execute(f"SELECT COUNT(*) AS n FROM {t}").fetchone()["n"])
        except Exception:
            out[t] = 0
    return out


def build_overview(conn, cwd: str) -> dict[str, Any]:
    root = ev.resolve_project_root(cwd)
    project = ev.find_project(conn, cwd)
    ident = ev.identity_dict(ev.get_identity(conn))
    versions = ev._identity_version_rows(conn, include_profile=False)
    project_id = int(project["id"]) if project is not None else None
    understanding = ev._load_understanding(conn, project_id) if project_id is not None else None
    workstreams = []
    if project_id is not None:
        workstreams = [ev.workstream_dict(r) for r in conn.execute(
            "SELECT * FROM workstreams WHERE project_id=? ORDER BY updated_ts DESC, id DESC",
            (project_id,),
        ).fetchall()]
    projects = [
        {"id": int(r["id"]), "root": r["root"], "name": r["name"]}
        for r in conn.execute("SELECT id, root, name FROM projects ORDER BY name, id").fetchall()
    ]
    return {
        "identity": ident,
        "identity_versions": versions,
        "project": ({"id": project_id, "root": project["root"], "name": project["name"]}
                    if project is not None else
                    {"id": None, "root": root, "name": os.path.basename(root) or root}),
        "projects": projects,
        "workstreams": workstreams,
        "understanding": understanding,
        "sync": ev.sync_summary(conn),
        "learning_enabled": ev.learning_enabled(conn),
        "project_disabled": ev.project_tracking_disabled(conn, root),
        "counts": _table_counts(conn),
        "store": {"home": str(ev.store_dir())},
    }


def build_sessions(conn, qs: dict[str, list[str]], cwd: str) -> dict[str, Any]:
    limit = _limit_from(qs, 100)
    project_id = None
    if (qs.get("project_only") or ["0"])[0] == "1":
        project = ev.find_project(conn, cwd)
        if project is not None:
            project_id = int(project["id"])
    where = ""
    params: list[Any] = []
    if project_id is not None:
        where = " WHERE s.project_id=?"
        params.append(project_id)
    rows = conn.execute(
        "SELECT s.id, s.project_id, p.root AS project_root, p.name AS project_name, s.workstream_id,"
        " w.key AS workstream_key, s.status, s.objective, s.next_action, s.context_injections,"
        " s.context_chars_total, s.created_ts, s.updated_ts, s.title,"
        " (SELECT COUNT(*) FROM session_snapshots sn WHERE sn.session_id=s.id) AS snapshot_count"
        " FROM sessions s JOIN projects p ON p.id=s.project_id"
        " LEFT JOIN workstreams w ON w.id=s.workstream_id" + where +
        " ORDER BY s.updated_ts DESC, s.id DESC LIMIT ?",
        (*params, limit),
    ).fetchall()
    items = [dict(r) for r in rows]
    return {"sessions": items, "count": len(items)}


def build_snapshots(conn, qs: dict[str, list[str]]) -> dict[str, Any]:
    limit = _limit_from(qs, 100)
    session_id = (qs.get("session") or [""])[0].strip()
    if session_id:
        rows = conn.execute(
            "SELECT * FROM session_snapshots WHERE session_id=? ORDER BY ts DESC, id DESC LIMIT ?",
            (session_id, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM session_snapshots ORDER BY ts DESC, id DESC LIMIT ?", (limit,)
        ).fetchall()
    return {"snapshots": [ev.snapshot_dict(r) for r in rows], "count": len(rows)}


def build_decisions(conn, qs: dict[str, list[str]], cwd: str) -> dict[str, Any]:
    limit = _limit_from(qs, 200)
    only_project = (qs.get("project_only") or ["0"])[0] == "1"
    show_all = (qs.get("all") or ["1"])[0] != "0"
    where: list[str] = []
    params: list[Any] = []
    if only_project:
        project = ev.find_project(conn, cwd)
        if project is not None:
            where.append("d.project_id=?")
            params.append(int(project["id"]))
    if not show_all:
        where.append("d.status='active'")
    sql = (
        "SELECT d.id, d.project_id, p.name AS project_name, d.workstream_id, w.key AS workstream_key,"
        " d.session_id, d.decision, d.reasoning_json, d.alternatives_json, d.status, d.supersedes,"
        " d.source, d.created_ts, d.updated_ts"
        " FROM decisions d JOIN projects p ON p.id=d.project_id"
        " LEFT JOIN workstreams w ON w.id=d.workstream_id"
    )
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY d.updated_ts DESC, d.id DESC LIMIT ?"
    params.append(limit)
    items = []
    for r in conn.execute(sql, params).fetchall():
        d = dict(r)
        d["reasoning"] = ev._loads_json(d.pop("reasoning_json"), [])
        d["alternatives"] = ev._loads_json(d.pop("alternatives_json"), [])
        items.append(d)
    return {"decisions": items, "count": len(items)}


def build_events(conn, qs: dict[str, list[str]]) -> dict[str, Any]:
    limit = _limit_from(qs, 100)
    items = []
    for r in conn.execute(
        "SELECT id, ts, session_id, project_id, identity_id, type, payload_json, source_event_id"
        " FROM events ORDER BY ts DESC, id DESC LIMIT ?", (limit,)
    ).fetchall():
        d = dict(r)
        d["payload"] = ev._loads_json(d.pop("payload_json"), {})
        items.append(d)
    return {"events": items, "count": len(items)}


def build_understanding(conn, cwd: str) -> dict[str, Any]:
    root = ev.resolve_project_root(cwd)
    project = ev.find_project(conn, cwd)
    if project is None:
        return {
            "project": {"id": None, "root": root, "name": os.path.basename(root) or root},
            "understanding": None, "history": [],
        }
    pid = int(project["id"])
    return {
        "project": {"id": pid, "root": project["root"], "name": project["name"]},
        "understanding": ev._load_understanding(conn, pid),
        "history": ev._understanding_history(conn, pid),
    }


def build_profile(conn, cwd: str) -> dict[str, Any]:
    payload = ev._profile_payload(conn, cwd)
    payload["generated_ts"] = time.time()
    return payload


def build_sync(conn) -> dict[str, Any]:
    items = []
    for r in conn.execute(
        "SELECT id, op_key, target, action, status, attempts, last_error, next_retry_ts,"
        " created_ts, updated_ts, applied_ts, payload_json, desired_state_json"
        " FROM sync_operations ORDER BY id DESC LIMIT 200"
    ).fetchall():
        d = dict(r)
        d["payload"] = ev._loads_json(d.pop("payload_json"), {})
        d["desired_state"] = ev._loads_json(d.pop("desired_state_json"), {})
        items.append(d)
    return {"summary": ev.sync_summary(conn), "operations": items, "count": len(items)}


def build_report(conn, qs: dict[str, list[str]], cwd: str) -> dict[str, Any]:
    since = (qs.get("since") or ["7d"])[0]
    return ev.build_report_payload(conn, cwd, since=since)


def build_live(conn, cwd: str) -> dict[str, Any]:
    return {"status": "ok", "read_only": True, "ts": time.time(), "project_root": ev.resolve_project_root(cwd)}


class EvolveHandler(BaseHTTPRequestHandler):
    server_version = "EvolveWeb/1.0"
    default_cwd = os.getcwd()

    def log_message(self, fmt: str, *args: Any) -> None:
        # Keep normal access logs quiet (only errors); optional debug via EVOLVE_WEB_DEBUG.
        if os.environ.get("EVOLVE_WEB_DEBUG") == "1":
            super().log_message(fmt, *args)

    def _send(self, status: int, body: bytes, content_type: str, extra_headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, status: int, obj: Any) -> None:
        body = json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _handle_error(self, exc: Exception) -> None:
        if isinstance(exc, ev.EvolveError):
            self._json(400, {"error": ev.sanitize_text(str(exc), 300, collapse=True)})
            return
        self._json(500, {"error": "internal error"})

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        cwd = _cwd_from(qs, str(self.server.base_cwd))  # type: ignore[attr-defined]
        try:
            if path in ("/", "/index.html"):
                try:
                    body = INDEX_FILE.read_bytes()
                except OSError:
                    self._json(404, {"error": "index.html not found"})
                    return
                self._send(200, body, "text/html; charset=utf-8", {
                    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
                                               "script-src 'unsafe-inline'; connect-src 'self'; "
                                               "img-src 'self' data:; base-uri 'none'; form-action 'none'",
                })
                return
            if path == "/api/live":
                self._json(200, build_live(ev.connect(), cwd))
                return
            known = {
                "/api/overview", "/api/sessions", "/api/snapshots", "/api/decisions",
                "/api/events", "/api/understanding", "/api/profile", "/api/sync", "/api/report",
            }
            if path not in known:
                self._json(404, {"error": "not found"})
                return
            conn = ev.connect()
            if path == "/api/overview":
                payload = build_overview(conn, cwd)
            elif path == "/api/sessions":
                payload = build_sessions(conn, qs, cwd)
            elif path == "/api/snapshots":
                payload = build_snapshots(conn, qs)
            elif path == "/api/decisions":
                payload = build_decisions(conn, qs, cwd)
            elif path == "/api/events":
                payload = build_events(conn, qs)
            elif path == "/api/understanding":
                payload = build_understanding(conn, cwd)
            elif path == "/api/profile":
                payload = build_profile(conn, cwd)
            elif path == "/api/report":
                payload = build_report(conn, qs, cwd)
            else:
                payload = build_sync(conn)
            self._json(200, payload)
        except Exception as exc:  # noqa: BLE001 - HTTP boundary must answer JSON
            self._handle_error(exc)

    def _reject(self) -> None:
        self._json(405, {"error": "method not allowed; this UI is read-only (GET only)"})

    do_POST = _reject
    do_PUT = _reject
    do_PATCH = _reject
    do_DELETE = _reject
    do_HEAD = _reject
    do_OPTIONS = _reject


class EvolveServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr: tuple[str, int], base_cwd: str | None = None):
        super().__init__(addr, EvolveHandler)
        self.base_cwd = os.path.realpath(os.path.abspath(base_cwd or os.getcwd()))


def create_server(host: str = "127.0.0.1", port: int = 8791, cwd: str | None = None) -> EvolveServer:
    return EvolveServer((host, int(port)), base_cwd=cwd)


def serve(port: int = 8791, host: str = "127.0.0.1", open_browser: bool = True,
          cwd: str | None = None) -> int:
    server = create_server(host, port, cwd)
    bound_host, bound_port = server.server_address[0], server.server_address[1]
    url = f"http://{bound_host}:{bound_port}/"
    print(f"Evolve web (read-only): {url}", flush=True)
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Evolve read-only web UI")
    ap.add_argument("--port", type=int, default=8791)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--no-open", action="store_true")
    ap.add_argument("--cwd")
    a = ap.parse_args()
    raise SystemExit(serve(port=a.port, host=a.host, open_browser=not a.no_open, cwd=a.cwd))
