#!/usr/bin/env python3
"""Tests for the read-only local web UI (evolve_web.py + web/index.html).

Uses temporary EVOLVE_HOME/MEMO_HOME/REWIND_HOME from EvolveTestBase and binds
an ephemeral loopback port (port 0); never touches real stores.
"""
from __future__ import annotations

import http.client
import json
import os
import sys
import threading
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import evolve as ev  # noqa: E402
import evolve_web  # noqa: E402
from test_evolve import EvolveTestBase  # noqa: E402


class WebTests(EvolveTestBase):
    def setUp(self) -> None:
        super().setUp()
        self._servers: list[tuple[evolve_web.EvolveServer, threading.Thread]] = []
        self._seed_web_data()

    def tearDown(self) -> None:
        for srv, thread in getattr(self, "_servers", []):
            srv.shutdown()
            srv.server_close()
            thread.join(timeout=3)
        super().tearDown()

    def _seed_web_data(self) -> None:
        self.evolve_json("workstream", "create", "Web UI", "--key", "web-ws",
                         "--objective", "Inspect Evolve timeline", "--session", "ses_web")
        self.evolve_json("session", "update", "--session", "ses_web",
                         "--objective", "Inspect timeline", "--next", "Verify API",
                         "--completed", "Setup", "--pending", "API")
        self.evolve_json("snapshot", "--session", "ses_web", "--note", "web snapshot")
        self.decision_text = "Use read-only web <script>window.__xss=1</script>"
        self.evolve_json("decide", self.decision_text, "--reason", "Transparency",
                         "--alt", "No UI", "--session", "ses_web")
        self.evolve_json("understanding", "set", "--cwd", self.work,
                         "--vision", "Read-only transparency for local agents",
                         "--principle", "Local-first", "--focus", "Timeline review",
                         "--question", "What does Evolve know?")
        self.evolve_json("identity", "set", "Evolve Web", "--property", "web_ui=true",
                         "--reason", "web test")
        conn = ev.connect()
        now = time.time() - 10
        with ev.write_txn(conn):
            project = ev.ensure_project(conn, str(self.work), now)
            pid = int(project["id"])
            cur = conn.execute(
                "INSERT INTO feedback(ts,session_id,project_id,source,category,signal,reason,summary,created_ts)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (now, "ses_web", pid, "user", "coding", "positive", "clear", "Helpful <b>feedback</b>", now),
            )
            fid = int(cur.lastrowid)
            cur = conn.execute(
                "INSERT INTO lessons(key,scope,project_id,statement,status,supporting_evidence,"
                "contradicting_evidence,distinct_tasks,distinct_sessions,distinct_projects,"
                "user_confirmations,first_seen_ts,last_seen_ts,confirmed_ts,memo_key,"
                "memo_sync_state,created_ts,updated_ts) VALUES(?,?,?,?,?,0,0,0,0,0,0,?,?,?,?,?,?,?)",
                ("coding.web-lesson", "project", pid, "Keep web read-only <img src=x onerror=alert(1)>",
                 "confirmed", now, now, now, "evolve-coding.web-lesson", "applied", now, now),
            )
            lid = int(cur.lastrowid)
            conn.execute(
                "INSERT INTO lesson_evidence(lesson_id,kind,feedback_id,effect,task_id,session_id,"
                "project_id,added_ts) VALUES(?,?,?,?,?,?,?,?)",
                (lid, "feedback", fid, "supports", "task_web", "ses_web", pid, now),
            )
            ev._recount_lesson(conn, lid, now)
            desired = {"key": "evolve-web-test", "scope": "global", "project_root": None, "text": "Web test"}
            payload = {"lesson_id": None, "key": "evolve-web-test", "text": "Web test",
                       "scope": "global", "project_root": None}
            ev.enqueue_sync_op(conn, "test:web:pref_set:v1", "pref_set", payload, desired, ts=now)
        conn.close()

    def _start_server(self) -> tuple[str, int]:
        srv = evolve_web.create_server("127.0.0.1", 0, cwd=str(self.work))
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        self._servers.append((srv, thread))
        host, port = srv.server_address[0], srv.server_address[1]
        return str(host), int(port)

    def _request(self, host: str, port: int, method: str, path: str,
                 body: bytes | None = None) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection(host, port, timeout=5)
        try:
            headers = {"Accept": "application/json"} if path.startswith("/api/") else {}
            if body is not None:
                headers["Content-Type"] = "application/json"
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, data
        finally:
            conn.close()

    def _get_json(self, host: str, port: int, path: str) -> dict:
        status, headers, data = self._request(host, port, "GET", path)
        self.assertEqual(status, 200, f"GET {path} -> {status}: {data[:300]!r}")
        self.assertIn("application/json", headers.get("content-type", ""))
        return json.loads(data.decode("utf-8"))

    def test_read_only_api_overview_timeline_profile_sync(self) -> None:
        host, port = self._start_server()
        root = os.path.realpath(str(self.work))

        overview = self._get_json(host, port, "/api/overview")
        self.assertEqual(overview["identity"]["name"], "Evolve Web")
        self.assertEqual(overview["identity"]["version"], 2)
        self.assertEqual(overview["project"]["root"], root)
        self.assertEqual(overview["understanding"]["vision"], "Read-only transparency for local agents")
        self.assertEqual(overview["understanding"]["version"], 1)
        self.assertIn("web-ws", [w["key"] for w in overview["workstreams"]])
        self.assertFalse(overview["project_disabled"])
        self.assertTrue(overview["learning_enabled"])
        self.assertEqual(overview["counts"]["sessions"], 1)
        self.assertGreaterEqual(overview["counts"]["session_snapshots"], 1)
        self.assertEqual(overview["counts"]["decisions"], 1)
        self.assertEqual(overview["counts"]["lessons"], 1)
        self.assertEqual(overview["counts"]["feedback"], 1)
        self.assertEqual(overview["sync"]["pending"], 1)
        self.assertEqual(overview["store"]["home"], str(self.home))

        sessions = self._get_json(host, port, "/api/sessions?limit=10")
        self.assertEqual(sessions["count"], 1)
        sess = sessions["sessions"][0]
        self.assertEqual(sess["id"], "ses_web")
        self.assertEqual(sess["workstream_key"], "web-ws")
        self.assertGreaterEqual(sess["snapshot_count"], 1)
        self.assertEqual(sess["objective"], "Inspect timeline")
        self.assertEqual(self._get_json(host, port, "/api/sessions?limit=1")["count"], 1)
        self.assertEqual(self._get_json(host, port, "/api/sessions?limit=1&project_only=1")["count"], 1)

        snaps = self._get_json(host, port, "/api/snapshots?session=ses_web&limit=5")
        self.assertGreaterEqual(snaps["count"], 1)
        snap = snaps["snapshots"][0]
        self.assertEqual(snap["session_id"], "ses_web")
        self.assertEqual(snap["note"], "web snapshot")
        self.assertTrue(snap["has_plan"])
        self.assertEqual(self._get_json(host, port, "/api/snapshots?limit=1")["count"], 1)

        decisions = self._get_json(host, port, "/api/decisions?all=1&limit=20")
        self.assertEqual(decisions["count"], 1)
        dec = decisions["decisions"][0]
        self.assertEqual(dec["decision"], self.decision_text)
        self.assertEqual(dec["reasoning"], ["Transparency"])
        self.assertEqual(dec["alternatives"], ["No UI"])
        self.assertEqual(dec["status"], "active")
        self.assertEqual(dec["source"], "agent")
        self.assertEqual(self._get_json(host, port, "/api/decisions?status=x")["count"], 1)

        events = self._get_json(host, port, "/api/events?limit=50")
        types = {e["type"] for e in events["events"]}
        self.assertIn("decision.recorded", types)
        self.assertIn("understanding.updated", types)
        self.assertIn("identity.updated", types)
        for e in events["events"]:
            self.assertIsInstance(e["payload"], dict)

        und = self._get_json(host, port, "/api/understanding")
        self.assertEqual(und["project"]["id"], overview["project"]["id"])
        self.assertEqual(und["understanding"]["current_focus"], "Timeline review")
        self.assertEqual(und["understanding"]["open_questions"][0]["text"], "What does Evolve know?")
        self.assertEqual(len(und["history"]), 1)
        self.assertEqual(und["history"][0]["version"], 1)
        self.assertEqual(und["history"][0]["reason"], "set understanding")

        profile = self._get_json(host, port, "/api/profile")
        self.assertEqual(profile["identity"]["name"], "Evolve Web")
        self.assertEqual([v["version"] for v in profile["identity_versions"]][:2], [2, 1])
        self.assertEqual(profile["preferences"]["source"], "memo")
        self.assertEqual(profile["preferences"]["preferences"], [])
        self.assertEqual(len(profile["lessons"]["confirmed"]), 1)
        self.assertIn("<img", profile["lessons"]["confirmed"][0]["statement"])
        self.assertEqual(profile["lessons"]["confirmed"][0]["memo_sync_state"], "applied")
        self.assertEqual(profile["understanding"]["vision"], "Read-only transparency for local agents")
        self.assertEqual(profile["sync"]["pending"], 1)
        self.assertIn("generated_ts", profile)

        sync = self._get_json(host, port, "/api/sync")
        self.assertEqual(sync["summary"]["pending"], 1)
        self.assertEqual(sync["count"], 1)
        op = sync["operations"][0]
        self.assertEqual(op["op_key"], "test:web:pref_set:v1")
        self.assertEqual(op["action"], "pref_set")
        self.assertEqual(op["status"], "pending")
        self.assertIsInstance(op["payload"], dict)
        self.assertIsInstance(op["desired_state"], dict)
        self.assertEqual(op["desired_state"]["key"], "evolve-web-test")

        report = self._get_json(host, port, "/api/report?since=7d")
        self.assertEqual(report["since"], "7d")
        self.assertEqual(report["counts"]["feedback"], 1)
        self.assertEqual(report["counts"]["lessons_confirmed"], 1)
        self.assertIn("corrections", report["friction"]["components"])
        self.assertEqual(report["friction"]["components"]["corrections"]["weight"], 10)
        self.assertEqual(report["sync"]["pending"], 1)

        live = self._get_json(host, port, "/api/live")
        self.assertEqual(live["status"], "ok")
        self.assertTrue(live["read_only"])
        self.assertEqual(live["project_root"], root)

        # Explicit cwd query param resolves the same project.
        und2 = self._get_json(host, port, f"/api/understanding?cwd={root}")
        self.assertEqual(und2["understanding"]["version"], 1)

    def test_web_html_is_local_and_xss_safe_and_mutations_are_rejected(self) -> None:
        host, port = self._start_server()
        index = ROOT / "web" / "index.html"
        html = index.read_text(encoding="utf-8")
        self.assertIn("read-only", html)
        self.assertIn("textContent", html)
        self.assertNotIn("innerHTML", html)
        self.assertNotIn("outerHTML", html)
        self.assertNotIn("insertAdjacentHTML", html)
        self.assertNotIn("document.write", html)
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)
        self.assertNotRegex(html, r"<script[^>]+\bsrc=")
        self.assertNotRegex(html, r"<link[^>]+\bhref=")
        self.assertNotIn("@import", html)

        status, headers, body = self._request(host, port, "GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("content-type", ""))
        self.assertIn("default-src 'none'", headers.get("content-security-policy", ""))
        self.assertIn("script-src 'unsafe-inline'", headers.get("content-security-policy", ""))
        self.assertEqual(headers.get("cache-control"), "no-store")
        self.assertIn("read-only", body.decode("utf-8"))

        # Unknown paths return JSON 404.
        for path in ("/api/does-not-exist", "/api/overview/extra", "/nope"):
            status, headers, body = self._request(host, port, "GET", path)
            self.assertEqual(status, 404, path)
            self.assertEqual(json.loads(body.decode("utf-8"))["error"], "not found")
            self.assertIn("application/json", headers.get("content-type", ""))

        # Every mutating / non-GET method is rejected with 405 and leaves data untouched.
        before = self._get_json(host, port, "/api/understanding")
        payload = json.dumps({"vision": "HACKED"}).encode("utf-8")
        for method in ("POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"):
            status, headers, body = self._request(host, port, method, "/api/understanding", body=payload)
            self.assertEqual(status, 405, method)
            if method != "HEAD":
                obj = json.loads(body.decode("utf-8"))
                self.assertIn("GET only", obj["error"])
        after = self._get_json(host, port, "/api/understanding")
        self.assertEqual(after["understanding"]["vision"], before["understanding"]["vision"])
        self.assertNotEqual(after["understanding"]["vision"], "HACKED")

        # Data containing HTML stays raw in JSON; safety relies on DOM textContent (asserted above).
        decisions = self._get_json(host, port, "/api/decisions?all=1")
        self.assertEqual(decisions["decisions"][0]["decision"], self.decision_text)


if __name__ == "__main__":
    unittest.main()
