#!/usr/bin/env python3
"""Unit/integration tests for evolve.py.

Run with: /usr/bin/python3 -m unittest discover -s tests -v
Tests use temporary EVOLVE_HOME / MEMO_HOME / REWIND_HOME and git repos; they
never touch the real stores.
"""
from __future__ import annotations

import hashlib
import json
import os
import shlex
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVOLVE_PY = ROOT / "evolve.py"
# Unit tests use self-contained fixture CLIs so the suite never depends on the
# sibling memo/rewind checkouts (and never touches their real stores).
FIXTURES = Path(__file__).resolve().parent / "fixtures"
MEMO_PY = FIXTURES / "fake_memo.py"
REWIND_PY = FIXTURES / "fake_rewind.py"

sys.path.insert(0, str(ROOT))
import evolve as ev  # noqa: E402


class EvolveTestBase(unittest.TestCase):
    ENV_KEYS = ("EVOLVE_HOME", "MEMO_HOME", "REWIND_HOME", "MEMO_BIN", "REWIND_BIN", "EVOLVE_BIN", "EVOLVE_DISABLED")

    def setUp(self) -> None:
        self._saved_env = {k: os.environ.get(k) for k in self.ENV_KEYS}
        self.tmp = tempfile.TemporaryDirectory(prefix="evolve-test-")
        root = Path(self.tmp.name)
        self.root = root
        self.home = root / "home"
        self.memo_home = root / "memo"
        self.rewind_home = root / "rewind"
        self.bin_dir = root / "bin"
        self.work = root / "work"
        for d in (self.home, self.memo_home, self.rewind_home, self.bin_dir, self.work):
            d.mkdir(parents=True, exist_ok=True)
        self.work = Path(os.path.realpath(self.work))
        self._wrapper("memo", MEMO_PY)
        self._wrapper("rewind", REWIND_PY)
        self._wrapper("evolve", EVOLVE_PY)
        self.env = {**os.environ}
        for k in ("EVOLVE_DISABLED",):
            self.env.pop(k, None)
        self.env.update({
            "EVOLVE_HOME": str(self.home),
            "MEMO_HOME": str(self.memo_home),
            "REWIND_HOME": str(self.rewind_home),
            "MEMO_BIN": str(self.bin_dir / "memo"),
            "REWIND_BIN": str(self.bin_dir / "rewind"),
            "EVOLVE_BIN": str(self.bin_dir / "evolve"),
        })
        for k in self.ENV_KEYS:
            if k in self.env:
                os.environ[k] = self.env[k]
            else:
                os.environ.pop(k, None)
        self._git_init()

    def tearDown(self) -> None:
        for k, v in self._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def _wrapper(self, name: str, script: Path) -> None:
        path = self.bin_dir / name
        path.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(script))} \"$@\"\n", encoding="utf-8")
        path.chmod(0o755)

    def _git_init(self) -> None:
        self.git("init", "-q")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "user.name", "Evolve Test")
        (self.work / "a.txt").write_text("hello\n", encoding="utf-8")
        self.git("add", "a.txt")
        self.git("commit", "-qm", "init")

    def git(self, *args: str, cwd: Path | None = None) -> str:
        cp = subprocess.run(
            ["git", *args], cwd=str(cwd or self.work), capture_output=True, text=True,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"},
        )
        if cp.returncode != 0:
            raise AssertionError(f"git {' '.join(args)} failed: {cp.stderr}")
        return cp.stdout

    def evolve(self, *args: str, cwd: Path | None = None, input_text: str | None = None,
               env_extra: dict[str, str] | None = None, expect: int = 0) -> subprocess.CompletedProcess:
        env = {**self.env, **(env_extra or {})}
        cp = subprocess.run(
            [sys.executable, str(EVOLVE_PY), *args],
            cwd=str(cwd or self.work), input=input_text, capture_output=True, text=True, env=env,
        )
        if expect is not None and cp.returncode != expect:
            raise AssertionError(
                f"evolve {' '.join(args)} exit {cp.returncode} != {expect}\nstdout:{cp.stdout}\nstderr:{cp.stderr}"
            )
        return cp

    def evolve_json(self, *args: str, **kwargs) -> any:
        cp = self.evolve(*args, "--json", **kwargs)
        try:
            return json.loads(cp.stdout)
        except Exception as exc:
            raise AssertionError(f"invalid JSON from evolve {' '.join(args)}: {exc}\n{cp.stdout}\n{cp.stderr}") from exc

    def memo(self, *args: str, env_extra: dict[str, str] | None = None, expect: int = 0) -> subprocess.CompletedProcess:
        cp = subprocess.run(
            [self.env["MEMO_BIN"], *args], cwd=str(self.work), capture_output=True, text=True,
            env={**self.env, **(env_extra or {})},
        )
        if expect is not None and cp.returncode != expect:
            raise AssertionError(f"memo {' '.join(args)} exit {cp.returncode} != {expect}: {cp.stderr}")
        return cp

    def rewind(self, *args: str, expect: int = 0) -> subprocess.CompletedProcess:
        cp = subprocess.run(
            [self.env["REWIND_BIN"], *args], cwd=str(self.work), capture_output=True, text=True, env=self.env,
        )
        if expect is not None and cp.returncode != expect:
            raise AssertionError(f"rewind {' '.join(args)} exit {cp.returncode} != {expect}: {cp.stderr}")
        return cp

    def db(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.home / "evolve.db"))
        conn.row_factory = sqlite3.Row
        return conn

    def digest(self, session_id: str, trigger: str = "idle", *, first_user: str = "", last_user: str = "",
               todos=None, tool_counts=None, tool_errors: int = 0, title: str = "") -> dict:
        return {
            "sessionID": session_id, "trigger": trigger, "cwd": str(self.work), "title": title,
            "messages": {
                "firstUser": first_user, "lastUser": last_user, "lastAssistant": "",
                "userCount": 1 if first_user else 0, "assistantCount": 0,
            },
            "todos": todos, "tool_counts": tool_counts or {}, "tool_errors": tool_errors,
        }

    def plugin_snapshot(self, digest: dict, expect: int = 0) -> dict:
        cp = self.evolve("_snapshot", "--source", "plugin", "--trigger", digest.get("trigger", "idle"),
                         input_text=json.dumps(digest), expect=expect)
        return json.loads(cp.stdout)

    def make_session_snapshot(self, session_id: str, workstream_key: str, *, objective: str = "",
                              next_action: str = "", completed=None, pending=None,
                              first_user: str = "", todos=None, ts: float | None = None) -> dict:
        """Helper: create/attach workstream (if needed), set manual state, snapshot once."""
        ws = self.evolve_json("workstream", "create", f"WS {workstream_key}", "--key", workstream_key,
                              "--objective", objective, "--session", session_id)
        if next_action or completed is not None or pending is not None:
            args = ["session", "update", "--session", session_id]
            if next_action:
                args += ["--next", next_action]
            for x in completed or []:
                args += ["--completed", x]
            for x in pending or []:
                args += ["--pending", x]
            self.evolve(*args, "--json")
        if ts is not None:
            # Direct timestamp injection is used only by prune tests.
            conn = ev.connect()
            with ev.write_txn(conn):
                conn.execute("UPDATE sessions SET manual_json=?, updated_ts=? WHERE id=?",
                             (json.dumps({k: v for k, v in {
                                 "objective": objective or None,
                                 "next_action": next_action or None,
                                 "completed": completed,
                                 "pending": pending,
                             }.items() if v is not None}), ts), session_id)
            conn.close()
        if todos is not None or first_user:
            return self.plugin_snapshot(self.digest(session_id, "idle", first_user=first_user,
                                                    todos=todos, title=objective))
        self.evolve("snapshot", "--session", session_id, "--json")
        return {"workstream": ws, "session_id": session_id}


class IdentityAndWorkstreamTests(EvolveTestBase):
    def test_identity_and_store_permissions(self) -> None:
        ident = self.evolve_json("identity", "show")
        self.assertEqual(ident["identity_id"], "reio-primary")
        self.assertEqual(ident["name"], "Evolve")
        self.assertEqual(ident["owner"], "reio")
        self.assertEqual(ident["version"], 1)
        self.assertEqual(ident["properties"], {
            "continuity": True, "adaptive_behavior": True,
            "cross_project_memory": True, "cross_model_identity": True,
        })
        self.assertEqual(stat.S_IMODE(self.home.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((self.home / "evolve.db").stat().st_mode), 0o600)
        conn = self.db()
        self.assertGreaterEqual(conn.execute("PRAGMA user_version").fetchone()[0], 1)
        conn.close()

    def test_default_tool_bins_follow_home_and_path(self) -> None:
        keys = ("HOME", "PATH", "MEMO_BIN", "REWIND_BIN")
        saved = {k: os.environ.get(k) for k in keys}
        try:
            fake_home = self.root / "fake-home"
            fake_home.mkdir()
            os.environ.pop("MEMO_BIN", None)
            os.environ.pop("REWIND_BIN", None)
            os.environ["HOME"] = str(fake_home)
            os.environ["PATH"] = ""
            self.assertEqual(ev.memo_bin(), str(fake_home / ".local" / "bin" / "memo"))
            self.assertEqual(ev.rewind_bin(), str(fake_home / ".local" / "bin" / "rewind"))
            path_dir = self.root / "custom-bin"
            path_dir.mkdir()
            for name in ("memo", "rewind"):
                target = path_dir / name
                target.write_text("#!/bin/sh\n", encoding="utf-8")
                target.chmod(0o755)
            os.environ["PATH"] = str(path_dir)
            self.assertEqual(ev.memo_bin(), str(path_dir / "memo"))
            self.assertEqual(ev.rewind_bin(), str(path_dir / "rewind"))
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_workstream_create_list_show_update_attach_rules(self) -> None:
        p1 = self.evolve_json("workstream", "create", "Memo database", "--objective", "Develop memory storage",
                              "--key", "memo-database", "--session", "ses_A")
        self.assertEqual(p1["workstream"]["key"], "memo-database")
        self.assertTrue(p1["attached"])
        p2 = self.evolve_json("workstream", "create", "Memo UI", "--objective", "Fix session list", "--key", "memo-ui")
        self.assertEqual(p2["workstream"]["status"], "active")
        # duplicate key
        dup = self.evolve("workstream", "create", "Dup", "--key", "memo-database", expect=1)
        self.assertIn("already exists", dup.stderr)
        # invalid key
        bad = self.evolve("workstream", "create", "Bad", "--key", "Bad Key!", expect=1)
        self.assertIn("invalid workstream key", bad.stderr)
        # list active/paused
        lst = self.evolve_json("workstream", "list")
        self.assertEqual({w["key"] for w in lst}, {"memo-database", "memo-ui"})
        # show
        shown = self.evolve_json("workstream", "show", "memo-database")
        self.assertEqual(shown["workstream"]["objective"], "Develop memory storage")
        self.assertEqual(shown["snapshots"], [])
        self.assertEqual(shown["sessions_count"], 1)
        # attach before any snapshots is allowed without --reassign
        att = self.evolve_json("workstream", "attach", "memo-ui", "--session", "ses_A")
        self.assertEqual(att["workstream"]["key"], "memo-ui")
        # after a snapshot, reassigning needs --reassign
        self.evolve_json("snapshot", "--session", "ses_A")
        refused = self.evolve("workstream", "attach", "memo-database", "--session", "ses_A", expect=1)
        self.assertIn("already has snapshots", refused.stderr)
        ok = self.evolve_json("workstream", "attach", "memo-database", "--session", "ses_A", "--reassign")
        self.assertEqual(ok["workstream"]["key"], "memo-database")
        # update fields
        upd = self.evolve_json("workstream", "update", "memo-database", "--status", "paused",
                               "--objective", "New objective", "--next", "Implement validation")
        self.assertEqual(upd["status"], "paused")
        self.assertEqual(upd["objective"], "New objective")
        self.assertEqual(upd["next_action"], "Implement validation")
        # completed disappears from default list, visible with --all
        self.evolve_json("workstream", "update", "memo-ui", "--status", "completed")
        keys = {w["key"] for w in self.evolve_json("workstream", "list")}
        self.assertNotIn("memo-ui", keys)
        keys_all = {w["key"] for w in self.evolve_json("workstream", "list", "--all")}
        self.assertIn("memo-ui", keys_all)
        # attaching to a completed workstream is refused
        refused_completed = self.evolve("workstream", "attach", "memo-ui", "--session", "ses_new", expect=1)
        self.assertIn("cannot attach", refused_completed.stderr)
        # update requires a field
        self.evolve("workstream", "update", "memo-database", expect=1)

    def test_session_attach_command(self) -> None:
        self.evolve_json("workstream", "create", "Alpha", "--key", "alpha", "--objective", "Alpha work")
        out = self.evolve_json("session", "attach", "--session", "ses_X", "--workstream", "alpha")
        self.assertTrue(out["attached"])
        self.assertEqual(out["workstream"]["key"], "alpha")
        missing = self.evolve("session", "attach", "--session", "ses_X", "--workstream", "nope", expect=1)
        self.assertIn("not found", missing.stderr)


class SessionMigrationTests(EvolveTestBase):
    def _project_id(self, root: Path) -> int:
        conn = self.db()
        row = conn.execute("SELECT id FROM projects WHERE root=?", (os.path.realpath(str(root)),)).fetchone()
        conn.close()
        self.assertIsNotNone(row)
        return int(row["id"])

    def test_cross_project_attach_migrates_session_and_trace(self) -> None:
        other = self.root / "other-work"
        other.mkdir()
        self.evolve_json("workstream", "create", "Old goal", "--key", "old-goal",
                         "--objective", "Old objective", "--session", "ses_mig")
        self.evolve_json("session", "update", "--session", "ses_mig",
                         "--objective", "Migrated objective", "--next", "Migrated next",
                         "--pending", "Keep me")
        snap = self.evolve_json("snapshot", "--session", "ses_mig")["snapshot"]
        self.evolve_json("decide", "Keep decision", "--session", "ses_mig", "--reason", "Because")
        self.evolve_json("feedback", "add", "--category", "implementation_style", "--signal", "negative",
                         "--reason", "unnecessary-complexity", "--summary", "Too complex",
                         "--session", "ses_mig", "--task-id", "task-1")
        self.evolve_json("feedback", "add", "--category", "implementation_style", "--signal", "negative",
                         "--reason", "unnecessary-complexity", "--summary", "Too complex again",
                         "--session", "ses_fb_other", "--task-id", "task-2")
        reflected = self.evolve_json("reflect")
        self.assertEqual(len(reflected["created"]), 1)
        self.evolve_json("evaluate", "ses_mig", "--success")

        project_a = self._project_id(self.work)
        self.evolve_json("workstream", "create", "New goal", "--key", "new-goal",
                         "--objective", "New objective", "--cwd", other)
        project_b = self._project_id(other)
        att = self.evolve_json("workstream", "attach", "new-goal", "--session", "ses_mig",
                               "--cwd", other)
        self.assertTrue(att["attached"])
        self.assertEqual(att["workstream"]["key"], "new-goal")
        mig = att["migration"]
        self.assertTrue(mig["migrated"])
        self.assertEqual(mig["from_project_id"], project_a)
        self.assertEqual(mig["to_project_id"], project_b)
        self.assertEqual(mig["from_workstream_id"], self.evolve_json(
            "workstream", "show", "old-goal", cwd=self.work)["workstream"]["id"])
        self.assertEqual(mig["to_workstream_id"], att["workstream"]["id"])
        self.assertEqual(mig["snapshots_moved"], 1)
        self.assertEqual(mig["decisions_moved"], 1)
        self.assertEqual(mig["feedback_moved"], 1)
        self.assertEqual(mig["evaluations_moved"], 1)
        self.assertEqual(mig["lesson_evidence_moved"], 1)
        self.assertGreaterEqual(mig["telemetry_moved"], 1)
        self.assertGreaterEqual(mig["events_moved"], 2)

        conn = self.db()
        sess = conn.execute("SELECT * FROM sessions WHERE id='ses_mig'").fetchone()
        self.assertEqual(sess["project_id"], project_b)
        self.assertEqual(sess["workstream_id"], att["workstream"]["id"])
        manual = json.loads(sess["manual_json"])
        self.assertEqual(manual["objective"], "Migrated objective")
        self.assertEqual(manual["pending"], ["Keep me"])
        snaps = conn.execute(
            "SELECT project_id, workstream_id FROM session_snapshots WHERE session_id='ses_mig'"
        ).fetchall()
        self.assertEqual(len(snaps), 1)
        self.assertEqual(snaps[0]["project_id"], project_b)
        self.assertEqual(snaps[0]["workstream_id"], att["workstream"]["id"])
        for table in ("events", "telemetry", "decisions", "feedback", "evaluations", "lesson_evidence"):
            in_new = conn.execute(
                f"SELECT COUNT(*) AS n FROM {table} WHERE session_id='ses_mig' AND project_id=?",
                (project_b,),
            ).fetchone()["n"]
            in_old = conn.execute(
                f"SELECT COUNT(*) AS n FROM {table} WHERE session_id='ses_mig' AND project_id=?",
                (project_a,),
            ).fetchone()["n"]
            self.assertGreaterEqual(in_new, 1, table)
            self.assertEqual(in_old, 0, table)
        conn.close()

        # Old workstream no longer points at the migrated session/snapshot.
        old_ws = self.evolve_json("workstream", "show", "old-goal", cwd=self.work)
        self.assertEqual(old_ws["snapshots"], [])
        self.assertEqual(old_ws["sessions_count"], 0)
        self.assertIsNone(old_ws["workstream"]["last_session_id"])
        self.assertIsNone(old_ws["workstream"]["last_snapshot_id"])
        self.assertEqual(self.evolve_json("decisions", cwd=self.work), [])
        # New workstream owns the preserved snapshot and session; resume works from the new project.
        new_ws = self.evolve_json("workstream", "show", "new-goal", cwd=other)
        self.assertEqual(len(new_ws["snapshots"]), 1)
        self.assertEqual(new_ws["snapshots"][0]["id"], snap["id"])
        self.assertEqual(new_ws["snapshots"][0]["project_id"], project_b)
        self.assertEqual(new_ws["sessions_count"], 1)
        self.assertEqual(new_ws["workstream"]["last_session_id"], "ses_mig")
        self.assertEqual(new_ws["workstream"]["last_snapshot_id"], snap["id"])
        res = self.evolve_json("resume", "--cwd", other, "--session", "ses_mig")
        self.assertEqual(res["workstream"]["key"], "new-goal")
        self.assertEqual(res["snapshot"]["objective"], "Migrated objective")
        self.assertEqual(res["snapshot"]["next_action"], "Migrated next")
        self.assertIn("Keep decision", [d["decision"] for d in res["decisions"]])
        # Decision and a `session.migrated` audit event moved/landed in the new project.
        moved_decisions = self.evolve_json("decisions", cwd=other)
        self.assertEqual([d["decision"] for d in moved_decisions], ["Keep decision"])
        mig_events = self.evolve_json("events", "--session", "ses_mig", "--type", "session.migrated")
        self.assertEqual(len(mig_events), 1)
        self.assertEqual(mig_events[0]["project_id"], project_b)
        self.assertEqual(mig_events[0]["payload"]["from_project_id"], project_a)

    def test_context_auto_migrates_moved_session_and_picks_new_project_workstreams(self) -> None:
        other = self.root / "other-work"
        other.mkdir()
        self.evolve_json("workstream", "create", "Old Alpha", "--key", "alpha",
                         "--objective", "Alpha objective", "--session", "ses_move")
        self.evolve_json("session", "update", "--session", "ses_move",
                         "--objective", "Alpha saved state", "--next", "Alpha next step")
        self.evolve_json("snapshot", "--session", "ses_move")
        self.evolve_json("workstream", "create", "Beta site", "--key", "beta",
                         "--objective", "Build beta website", "--session", "ses_beta", cwd=other)
        self.evolve_json("snapshot", "--session", "ses_beta", cwd=other)
        project_a = self._project_id(self.work)
        project_b = self._project_id(other)

        # Continuing the old session from the new directory migrates it, then auto-attaches there.
        ctx = self.evolve_json("_context", "--session", "ses_move", "--mode", "first",
                               "--query", "continue beta work", "--cwd", other)
        self.assertTrue(ctx["attached"])
        self.assertTrue(ctx["auto_attached"])
        self.assertEqual(ctx["workstream"]["key"], "beta")
        self.assertIn("Workstream: beta — Build beta website", ctx["block"])
        conn = self.db()
        sess = conn.execute("SELECT project_id, workstream_id FROM sessions WHERE id='ses_move'").fetchone()
        self.assertEqual(sess["project_id"], project_b)
        self.assertEqual(sess["workstream_id"], ctx["workstream"]["id"])
        snaps = conn.execute(
            "SELECT project_id, workstream_id FROM session_snapshots WHERE session_id='ses_move'"
        ).fetchall()
        self.assertEqual(len(snaps), 1)
        self.assertEqual(snaps[0]["project_id"], project_b)
        self.assertEqual(snaps[0]["workstream_id"], ctx["workstream"]["id"])
        conn.close()
        old_ws = self.evolve_json("workstream", "show", "alpha", cwd=self.work)
        self.assertEqual(old_ws["snapshots"], [])
        self.assertEqual(old_ws["sessions_count"], 0)
        self.assertIsNone(old_ws["workstream"]["last_session_id"])
        self.assertIsNone(old_ws["workstream"]["last_snapshot_id"])

        # No strong match in the new project: still migrate, detach from the foreign workstream,
        # and offer the new project's workstream as a candidate.
        self.evolve_json("snapshot", "--session", "ses_cand")
        ctx2 = self.evolve_json("_context", "--session", "ses_cand", "--mode", "first",
                                "--query", "jätkame hoopis täiesti muud teemat", "--cwd", other)
        self.assertFalse(ctx2["attached"])
        self.assertFalse(ctx2["auto_attached"])
        self.assertEqual([c["key"] for c in ctx2["candidates"]], ["beta"])
        conn = self.db()
        cand = conn.execute("SELECT project_id, workstream_id FROM sessions WHERE id='ses_cand'").fetchone()
        self.assertEqual(cand["project_id"], project_b)
        self.assertIsNone(cand["workstream_id"])
        snap = conn.execute(
            "SELECT project_id, workstream_id FROM session_snapshots WHERE session_id='ses_cand'"
        ).fetchone()
        self.assertEqual(snap["project_id"], project_b)
        self.assertIsNone(snap["workstream_id"])
        conn.close()
        conn = self.db()
        self.assertEqual(
            conn.execute(
                "SELECT COUNT(*) AS n FROM session_snapshots WHERE session_id='ses_move' AND project_id=?",
                (project_a,),
            ).fetchone()["n"], 0)
        conn.close()

    def test_snapshot_auto_migration_and_explicit_migrate_commands(self) -> None:
        other = self.root / "other-work"
        other.mkdir()
        self.evolve_json("workstream", "create", "Old snap", "--key", "old-snap",
                         "--session", "ses_snapauto")
        self.evolve_json("session", "update", "--session", "ses_snapauto",
                         "--objective", "Keep objective", "--next", "Keep next")
        self.evolve_json("snapshot", "--session", "ses_snapauto")
        # A snapshot taken through the plugin/CLI from the new directory migrates the session first.
        snap_res = self.evolve_json("snapshot", "--session", "ses_snapauto",
                                    "--note", "from new project", cwd=other)
        self.assertIsNone(snap_res["skipped"])
        self.assertEqual(snap_res["snapshot"]["note"], "from new project")
        self.assertEqual(snap_res["snapshot"]["objective"], "Keep objective")
        project_b = self._project_id(other)
        conn = self.db()
        sess = conn.execute("SELECT project_id, workstream_id FROM sessions WHERE id='ses_snapauto'").fetchone()
        self.assertEqual(sess["project_id"], project_b)
        self.assertIsNone(sess["workstream_id"])
        self.assertTrue(all(r["project_id"] == project_b and r["workstream_id"] is None for r in conn.execute(
            "SELECT project_id, workstream_id FROM session_snapshots WHERE session_id='ses_snapauto'"
        ).fetchall()))
        conn.close()
        old_ws = self.evolve_json("workstream", "show", "old-snap", cwd=self.work)
        self.assertEqual(old_ws["snapshots"], [])
        self.assertEqual(old_ws["sessions_count"], 0)

        self.evolve_json("workstream", "create", "Beta work", "--key", "beta",
                         "--objective", "Beta objective", "--cwd", other)
        # Same-project explicit migrate: idempotent move flag, optional workstream attach.
        same = self.evolve_json("session", "migrate", "--session", "ses_snapauto",
                                "--workstream", "beta", "--cwd", other)
        self.assertFalse(same["migrated"])
        self.assertIsNone(same["migration"])
        self.assertEqual(same["workstream"]["key"], "beta")
        conn = self.db()
        self.assertEqual(conn.execute("SELECT workstream_id FROM sessions WHERE id='ses_snapauto'").fetchone()[0],
                         same["workstream"]["id"])
        self.assertTrue(all(r["workstream_id"] == same["workstream"]["id"] for r in conn.execute(
            "SELECT workstream_id FROM session_snapshots WHERE session_id='ses_snapauto'"
        ).fetchall()))
        conn.close()

        # Fresh session in project A -> explicit cross-project migrate with workstream.
        self.evolve_json("snapshot", "--session", "ses_explicit")
        moved = self.evolve_json("session", "migrate", "--session", "ses_explicit",
                                 "--workstream", "beta", "--cwd", other)
        self.assertTrue(moved["migrated"])
        self.assertEqual(moved["migration"]["snapshots_moved"], 1)
        self.assertEqual(moved["workstream"]["key"], "beta")
        again = self.evolve_json("session", "migrate", "--session", "ses_explicit", "--cwd", other)
        self.assertFalse(again["migrated"])
        conn = self.db()
        row = conn.execute("SELECT project_id, workstream_id FROM sessions WHERE id='ses_explicit'").fetchone()
        self.assertEqual(row["project_id"], project_b)
        self.assertEqual(row["workstream_id"], moved["workstream"]["id"])
        conn.close()

        # workstream create --session and session attach also migrate across projects.
        self.evolve_json("snapshot", "--session", "ses_create")
        created = self.evolve_json("workstream", "create", "Gamma", "--key", "gamma",
                                   "--session", "ses_create", "--cwd", other)
        self.assertTrue(created["attached"])
        self.assertTrue(created["migration"]["migrated"])
        self.assertEqual(created["migration"]["snapshots_moved"], 1)
        conn = self.db()
        row = conn.execute("SELECT project_id, workstream_id FROM sessions WHERE id='ses_create'").fetchone()
        self.assertEqual(row["project_id"], project_b)
        self.assertEqual(row["workstream_id"], created["workstream"]["id"])
        self.assertEqual(conn.execute(
            "SELECT workstream_id FROM session_snapshots WHERE session_id='ses_create'"
        ).fetchone()[0], created["workstream"]["id"])
        conn.close()

        self.evolve_json("snapshot", "--session", "ses_attach")
        attached = self.evolve_json("session", "attach", "--session", "ses_attach",
                                    "--workstream", "beta", "--cwd", other)
        self.assertTrue(attached["attached"])
        self.assertTrue(attached["migration"]["migrated"])
        conn = self.db()
        row = conn.execute("SELECT project_id, workstream_id FROM sessions WHERE id='ses_attach'").fetchone()
        self.assertEqual(row["project_id"], project_b)
        self.assertEqual(row["workstream_id"], attached["workstream"]["id"])
        conn.close()

    def test_update_decide_feedback_and_tag_task_auto_migrate_sessions(self) -> None:
        other = self.root / "other-work"
        other.mkdir()
        for sid in ("ses_up", "ses_dec", "ses_fb", "ses_tag"):
            self.evolve_json("snapshot", "--session", sid)
        project_a = self._project_id(self.work)
        upd = self.evolve_json("session", "update", "--session", "ses_up",
                               "--objective", "Elsewhere", "--next", "Next elsewhere", "--cwd", other)
        self.assertEqual(upd["manual"]["objective"], "Elsewhere")
        dec = self.evolve_json("decide", "Migrated decision", "--session", "ses_dec", "--cwd", other)
        fb = self.evolve_json("feedback", "add", "--category", "implementation_style",
                              "--signal", "negative", "--reason", "unnecessary-complexity",
                              "--summary", "Moved feedback", "--session", "ses_fb", "--cwd", other)
        tag = self.evolve_json("tag_task", "--session", "ses_tag", "--task-class", "feature-broad",
                               "--cwd", other)
        project_b = self._project_id(other)
        self.assertEqual(dec["project_id"], project_b)
        self.assertEqual(fb["project_id"], project_b)
        self.assertEqual(tag["project_id"], project_b)
        self.assertEqual(tag["task_class"], "feature-broad")
        conn = self.db()
        for sid in ("ses_up", "ses_dec", "ses_fb", "ses_tag"):
            row = conn.execute("SELECT project_id FROM sessions WHERE id=?", (sid,)).fetchone()
            self.assertEqual(row["project_id"], project_b, sid)
            snap = conn.execute(
                "SELECT project_id, workstream_id FROM session_snapshots WHERE session_id=?", (sid,)
            ).fetchone()
            self.assertEqual(snap["project_id"], project_b, sid)
            self.assertIsNone(snap["workstream_id"], sid)
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) AS n FROM session_snapshots WHERE session_id=? AND project_id=?",
                (sid, project_a),
            ).fetchone()["n"], 0, sid)
        conn.close()


class SnapshotAndGitTests(EvolveTestBase):
    def test_manual_snapshot_dedupe_state_and_git_fields(self) -> None:
        upd = self.evolve_json("session", "update", "--session", "ses_1", "--objective", "Build X",
                               "--next", "Step Y", "--completed", "A", "--pending", "B", "--blocked", "C")
        self.assertEqual(upd["manual"]["objective"], "Build X")
        snap = self.evolve_json("snapshot", "--session", "ses_1", "--note", "first")
        self.assertIsNone(snap["skipped"])
        s = snap["snapshot"]
        self.assertEqual(s["objective"], "Build X")
        self.assertEqual(s["next_action"], "Step Y")
        self.assertEqual(s["state"], {"completed": ["A"], "pending": ["B"], "blocked": ["C"]})
        self.assertTrue(s["working_tree_clean"])
        self.assertIsNone(s["dirty_fingerprint"])
        self.assertEqual(s["dirty_fingerprint_status"], "ok")
        self.assertEqual(s["git_commit"], self.git("rev-parse", "HEAD").strip())
        self.assertEqual(s["trigger"], "manual")
        # unchanged snapshot -> skipped
        snap2 = self.evolve_json("snapshot", "--session", "ses_1")
        self.assertEqual(snap2["skipped"], "unchanged")
        self.assertEqual(snap2["snapshot"]["id"], s["id"])
        # changing a file changes the git fingerprint -> new snapshot
        (self.work / "a.txt").write_text("changed\n", encoding="utf-8")
        snap3 = self.evolve_json("snapshot", "--session", "ses_1")
        self.assertIsNone(snap3["skipped"])
        s3 = snap3["snapshot"]
        self.assertNotEqual(s3["id"], s["id"])
        self.assertFalse(s3["working_tree_clean"])
        self.assertTrue(s3["dirty_fingerprint"].startswith("sha256:"))
        self.assertEqual(s3["dirty_fingerprint_status"], "ok")
        self.assertIn("a.txt", s3["dirty_files"])
        # clearing manual fields falls back to todo/derived values
        self.evolve_json("session", "update", "--session", "ses_1", "--completed", "", "--objective", "")
        # (only checks CLI accepts empty-string clear; state derives from empty manual lists)
        # input validation
        self.evolve("session", "update", "--session", "ses_1", "--signals-json", "[1,2]", expect=1)

    def test_dirty_fingerprint_is_content_sensitive(self) -> None:
        def snap() -> dict:
            return self.evolve_json("snapshot", "--session", "ses_fp")["snapshot"]

        s0 = snap()
        self.assertTrue(s0["working_tree_clean"])
        self.assertIsNone(s0["dirty_fingerprint"])

        (self.work / "a.txt").write_text("version one\n", encoding="utf-8")
        s1 = snap()
        f1 = s1["dirty_fingerprint"]
        self.assertIsNotNone(f1)
        self.assertEqual(s1["dirty_fingerprint_status"], "ok")

        # same HEAD, same dirty status, different tracked content -> different fingerprint
        (self.work / "a.txt").write_text("version two\n", encoding="utf-8")
        s2 = snap()
        f2 = s2["dirty_fingerprint"]
        self.assertNotEqual(f1, f2)
        self.assertEqual(s1["git_commit"], s2["git_commit"])
        self.assertFalse(s1["working_tree_clean"])
        self.assertFalse(s2["working_tree_clean"])

        # untracked file content is included
        (self.work / "new.txt").write_text("untracked one\n", encoding="utf-8")
        f3 = snap()["dirty_fingerprint"]
        self.assertNotEqual(f2, f3)
        (self.work / "new.txt").write_text("untracked two\n", encoding="utf-8")
        f4 = snap()["dirty_fingerprint"]
        self.assertNotEqual(f3, f4)
        # identical state (same content) would dedupe; verify via module git_info directly
        g_a = ev.git_info(str(self.work))
        g_b = ev.git_info(str(self.work))
        self.assertEqual(g_a["dirty_fingerprint"], g_b["dirty_fingerprint"])
        self.assertEqual(g_a["dirty_fingerprint_status"], "ok")

        # clean after commit -> unambiguous
        self.git("add", "a.txt", "new.txt")
        self.git("commit", "-qm", "second")
        s5 = snap()
        self.assertTrue(s5["working_tree_clean"])
        self.assertIsNone(s5["dirty_fingerprint"])
        self.assertEqual(s5["dirty_fingerprint_status"], "ok")

    def test_dirty_fingerprint_truncated_when_many_untracked(self) -> None:
        for i in range(205):
            (self.work / f"u{i:03d}.txt").write_text(f"x{i}\n", encoding="utf-8")
        info = ev.git_info(str(self.work))
        self.assertFalse(info["working_tree_clean"])
        self.assertEqual(info["dirty_fingerprint_status"], "truncated")
        self.assertIsNotNone(info["dirty_fingerprint"])

    def test_outside_git_repo_and_trust_medium(self) -> None:
        plain = Path(self.tmp.name) / "plain"
        plain.mkdir()
        self.evolve_json("workstream", "create", "Plain", "--key", "plain", "--objective", "Do work",
                         "--session", "ses_plain", cwd=plain)
        digest = self.digest("ses_plain", "idle", first_user="Do work")
        digest["cwd"] = str(plain)
        self.evolve("_snapshot", "--source", "plugin", "--trigger", "idle", "--cwd", str(plain),
                    input_text=json.dumps(digest))
        ctx = self.evolve_json("_context", "--cwd", str(plain), "--session", "ses_plain2", "--mode", "first",
                               "--query", "plain", cwd=plain)
        self.assertTrue(ctx["attached"])
        self.assertEqual(ctx["snapshot"]["working_tree_clean"], None)
        self.assertEqual(ctx["trust"]["level"], "medium")
        self.assertIn("Trust: medium — unverified", ctx["block"])
        self.assertIn("git unavailable", ctx["block"])


class ContextAndDecisionTests(EvolveTestBase):
    def test_workstream_candidates_vs_auto_attach_and_resume_selection(self) -> None:
        # Workstream A with an older snapshot
        ws_a = self.evolve_json("workstream", "create", "Memo database", "--key", "memo-database",
                                "--objective", "Develop memory storage", "--session", "ses_A")
        self.evolve_json("session", "update", "--session", "ses_A", "--objective", "Implement experience storage",
                         "--next", "Implement validation layer",
                         "--completed", "Database schema", "--pending", "Experience validation")
        self.evolve("snapshot", "--session", "ses_A", "--json")
        # Workstream B & C with newer snapshots
        self.evolve_json("workstream", "create", "Memo UI", "--key", "memo-ui",
                         "--objective", "Fix session list", "--session", "ses_B")
        self.evolve("snapshot", "--session", "ses_B", "--json")
        time.sleep(0.01)
        self.evolve_json("workstream", "create", "Memo search", "--key", "memo-search",
                         "--objective", "Test new ranking algorithm", "--session", "ses_C")
        self.evolve("snapshot", "--session", "ses_C", "--json")

        # Ambiguous new session: Estonian query doesn't token-match English keys -> candidates, no auto-attach
        ctx1 = self.evolve_json("_context", "--session", "ses_D", "--mode", "first",
                                "--query", "jätkame andmebaasi arendamist")
        self.assertFalse(ctx1["attached"])
        self.assertFalse(ctx1["auto_attached"])
        self.assertIsNone(ctx1["workstream"])
        self.assertEqual(len(ctx1["candidates"]), 3)
        self.assertIn("Workstream candidates", ctx1["block"])
        self.assertNotIn("Previous session snapshot", ctx1["block"])
        self.assertIn("memo-database", ctx1["block"])
        conn = self.db()
        row = conn.execute("SELECT workstream_id FROM sessions WHERE id='ses_D'").fetchone()
        conn.close()
        self.assertIsNone(row["workstream_id"])

        # Clear token match -> auto-attach, resume must come from workstream A (not newest C)
        ctx2 = self.evolve_json("_context", "--session", "ses_D", "--mode", "first",
                                "--query", "please continue memo-database work")
        self.assertTrue(ctx2["attached"])
        self.assertTrue(ctx2["auto_attached"])
        self.assertEqual(ctx2["workstream"]["key"], "memo-database")
        self.assertEqual(ctx2["candidates"], [])
        self.assertEqual(ctx2["snapshot"]["session_id"], "ses_A")
        self.assertEqual(ctx2["snapshot"]["objective"], "Implement experience storage")
        self.assertEqual(ctx2["snapshot"]["next_action"], "Implement validation layer")
        self.assertEqual(ctx2["trust"]["level"], "high")
        self.assertIn("<evolve-context>", ctx2["block"])
        self.assertIn("Workstream: memo-database — Develop memory storage", ctx2["block"])
        self.assertIn("Objective: Implement experience storage", ctx2["block"])
        self.assertIn("Next: Implement validation layer", ctx2["block"])
        self.assertIn("Pending: Experience validation", ctx2["block"])
        self.assertIn("Completed: Database schema", ctx2["block"])
        self.assertIn("Trust: high — git verified", ctx2["block"])
        self.assertLessEqual(len(ctx2["block"]), 1500)
        # telemetry + session counters recorded
        conn = self.db()
        srow = conn.execute("SELECT workstream_id, context_injections, context_chars_total FROM sessions WHERE id='ses_D'").fetchone()
        self.assertEqual(srow["workstream_id"], ctx2["workstream"]["id"])
        self.assertEqual(srow["context_injections"], 2)  # ctx1 + ctx2 both produced blocks
        self.assertEqual(srow["context_chars_total"], len(ctx1["block"]) + len(ctx2["block"]))
        trow = conn.execute("SELECT COUNT(*) AS n FROM telemetry WHERE type='context.injected' AND session_id='ses_D'").fetchone()
        self.assertEqual(trow["n"], 2)
        conn.close()

        # Public resume chooses attached workstream for a session and supports explicit --workstream
        res = self.evolve_json("resume", "--session", "ses_D")
        self.assertEqual(res["workstream"]["key"], "memo-database")
        self.assertEqual(res["snapshot"]["session_id"], "ses_A")
        res_c = self.evolve_json("resume", "--workstream", "memo-search")
        self.assertEqual(res_c["snapshot"]["session_id"], "ses_C")
        # Unknown workstream -> error
        self.evolve("resume", "--workstream", "nope", expect=1)

    def test_planless_read_only_snapshot_does_not_overwrite_workstream_state(self) -> None:
        self.evolve_json("workstream", "create", "Plan WS", "--key", "plan-ws", "--objective", "Ship planner",
                         "--session", "ses_plan_a")
        self.evolve_json("session", "update", "--session", "ses_plan_a", "--objective", "Planner objective",
                         "--next", "Implement planner", "--completed", "Design", "--pending", "Implement planner")
        snap_a = self.evolve("snapshot", "--session", "ses_plan_a", "--json").stdout
        snap_a_id = json.loads(snap_a)["snapshot"]["id"]
        # A read-only continuation session: attached, discusses, makes no file changes and sets no manual state/todos.
        self.evolve_json("session", "attach", "--session", "ses_plan_b", "--workstream", "plan-ws")
        digest = self.digest("ses_plan_b", "execution", first_user="Kus me pooleli jäime? Ära midagi muuda.")
        self.plugin_snapshot(digest)
        conn = self.db()
        rows = conn.execute("SELECT id, has_plan, next_action FROM session_snapshots WHERE session_id='ses_plan_b'").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["has_plan"], 0)
        conn.close()
        # Workstream pointers/state must still point at the planful snapshot from session A.
        ws = self.evolve_json("workstream", "show", "plan-ws")["workstream"]
        self.assertEqual(ws["last_session_id"], "ses_plan_a")
        self.assertEqual(ws["last_snapshot_id"], snap_a_id)
        self.assertEqual(ws["next_action"], "Implement planner")
        res = self.evolve_json("resume", "--workstream", "plan-ws")
        self.assertEqual(res["snapshot"]["session_id"], "ses_plan_a")
        self.assertEqual(res["snapshot"]["objective"], "Planner objective")
        self.assertEqual(res["snapshot"]["state"]["pending"], ["Implement planner"])
        # A compaction context for the read-only session falls back to the workstream's planful snapshot.
        ctx = self.evolve_json("_context", "--session", "ses_plan_b", "--mode", "compaction", "--query", "continue")
        self.assertEqual(ctx["snapshot"]["session_id"], "ses_plan_a")
        self.assertIn("Objective: Planner objective", ctx["block"])
        self.assertIn("Pending: Implement planner", ctx["block"])
        self.assertIn("Next: Implement planner", ctx["block"])

    def test_generic_verb_in_objective_does_not_auto_attach(self) -> None:
        # Active workstream objective has "Add SQLite persistence to the notes app"; a new task that
        # merely shares the generic verb "add"/"note" must NOT auto-attach; candidates are shown and
        # the session stays unassigned until the agent explicitly attaches/creates a workstream.
        self.evolve_json("workstream", "create", "Notes SQLite persistence", "--key", "notes-persistence",
                         "--objective", "Add SQLite persistence to the notes app", "--session", "ses_g1")
        self.evolve("snapshot", "--session", "ses_g1", "--json")
        ctx = self.evolve_json("_context", "--session", "ses_g2", "--mode", "first",
                               "--query", "Add text and tag search to the note data model. Kasuta todowrite-i plaaniks.")
        self.assertFalse(ctx["attached"])
        self.assertFalse(ctx["auto_attached"])
        self.assertIsNone(ctx["workstream"])
        self.assertEqual([c["key"] for c in ctx["candidates"]], ["notes-persistence"])
        self.assertIn("Workstream candidates", ctx["block"])
        conn = self.db()
        self.assertIsNone(conn.execute("SELECT workstream_id FROM sessions WHERE id='ses_g2'").fetchone()["workstream_id"])
        conn.close()
        # Explicit key phrase still auto-attaches (even though "notes" is the only token in the key).
        ctx2 = self.evolve_json("_context", "--session", "ses_g3", "--mode", "first",
                                "--query", "please continue notes-persistence")
        self.assertTrue(ctx2["auto_attached"])
        self.assertEqual(ctx2["workstream"]["key"], "notes-persistence")
        # Natural two-token phrase (key without hyphen) is strong enough too.
        ctx3 = self.evolve_json("_context", "--session", "ses_g4", "--mode", "first",
                                "--query", "jätkame notes persistence tööd")
        self.assertTrue(ctx3["auto_attached"])
        self.assertEqual(ctx3["workstream"]["key"], "notes-persistence")
        # A single generic content word is not enough (only 1 matched token, no exact phrase).
        ctx4 = self.evolve_json("_context", "--session", "ses_g5", "--mode", "first",
                                "--query", "add something unrelated")
        self.assertFalse(ctx4["auto_attached"])
        self.assertFalse(ctx4["attached"])

    def test_session_reassignment_moves_snapshots_and_repairs_old_workstream(self) -> None:
        # Workstream A with its own snapshot.
        self.evolve_json("workstream", "create", "Alpha", "--key", "alpha", "--objective", "Alpha goal",
                         "--session", "ses_ra")
        self.evolve_json("session", "update", "--session", "ses_ra", "--objective", "Alpha objective",
                         "--next", "Alpha next")
        self.evolve("snapshot", "--session", "ses_ra", "--json")
        snap_a = self.evolve_json("workstream", "show", "alpha")["snapshots"][0]["id"]
        # A new session gets an orphan snapshot while unassigned (like a periodic snapshot before the
        # agent has created its own workstream), then creates workstream beta and attaches to it.
        self.evolve_json("session", "attach", "--session", "ses_rb", "--workstream", "alpha", "--reassign")
        self.evolve("snapshot", "--session", "ses_rb", "--json")
        self.evolve_json("workstream", "create", "Beta", "--key", "beta", "--objective", "Beta goal",
                         "--session", "ses_rb", "--reassign")
        beta = self.evolve_json("workstream", "show", "beta")
        self.assertEqual(len(beta["snapshots"]), 1)
        self.assertEqual(beta["snapshots"][0]["session_id"], "ses_rb")
        self.assertEqual(beta["workstream"]["last_session_id"], "ses_rb")
        self.assertEqual(beta["workstream"]["last_snapshot_id"], beta["snapshots"][0]["id"])
        # Alpha's pointers were repaired back to its own remaining snapshot.
        alpha = self.evolve_json("workstream", "show", "alpha")["workstream"]
        self.assertEqual(alpha["last_session_id"], "ses_ra")
        self.assertEqual(alpha["last_snapshot_id"], snap_a)
        self.assertEqual(alpha["next_action"], "Alpha next")
        # Orphan snapshots of a session (workstream_id NULL) are adopted when the session is attached.
        self.evolve("snapshot", "--session", "ses_orphan", "--json")
        self.evolve("session", "update", "--session", "ses_orphan", "--objective", "Orphan objective")
        self.evolve("snapshot", "--session", "ses_orphan", "--json")
        self.evolve_json("session", "attach", "--session", "ses_orphan", "--workstream", "beta", "--reassign")
        beta2 = self.evolve_json("workstream", "show", "beta")["workstream"]
        self.assertEqual(beta2["last_session_id"], "ses_orphan")
        self.assertEqual(beta2["last_snapshot_id"],
                         self.evolve_json("workstream", "show", "beta")["snapshots"][0]["id"])
        # Title/model metadata from the digest is persisted on sessions.
        digest = self.digest("ses_meta", "idle", first_user="Meta task", title="Meta title")
        digest["model"] = {"providerID": "test", "id": "demo-model"}
        self.evolve("_snapshot", "--source", "auto", "--trigger", "idle", input_text=json.dumps(digest))
        conn = self.db()
        row = conn.execute("SELECT title, model_json FROM sessions WHERE id='ses_meta'").fetchone()
        conn.close()
        self.assertEqual(row["title"], "Meta title")
        self.assertEqual(json.loads(row["model_json"]), {"providerID": "test", "id": "demo-model"})

    def test_empty_project_context_and_budget(self) -> None:
        empty = self.evolve_json("_context", "--session", "ses_empty", "--mode", "first", "--query", "hello")
        self.assertEqual(empty["block"], "")
        self.assertEqual(empty["chars"], 0)
        self.assertEqual(empty["items"], [])
        conn = self.db()
        n = conn.execute("SELECT COUNT(*) AS n FROM telemetry WHERE type='context.injected' AND session_id='ses_empty'").fetchone()["n"]
        self.assertEqual(n, 0)
        conn.close()

        # Budget clamp and truncation with long workstream/decision content
        self.evolve_json("workstream", "create", "Mega", "--key", "mega", "--objective", "objective " * 60,
                         "--session", "ses_long")
        self.evolve_json("decide", "decision " * 100, "--reason", "reason", "--session", "ses_long")
        small = self.evolve_json("_context", "--session", "ses_long", "--mode", "first", "--query", "mega",
                                 "--budget", "120")
        self.assertLessEqual(len(small["block"]), 300)
        self.assertTrue(small["block"].startswith("<evolve-context>"))
        self.assertTrue(small["block"].endswith("</evolve-context>"))

    def test_decisions_supersede_status_context_query_and_secrets(self) -> None:
        d1 = self.evolve_json("decide", "Use PostgreSQL", "--reason", "Relational data requirements",
                              "--reason", "Vector search support", "--alt", "SQLite", "--session", "ses_dec",
                              "--source", "agent")
        self.assertEqual(d1["status"], "active")
        self.assertEqual(d1["reasoning"], ["Relational data requirements", "Vector search support"])
        self.assertEqual(d1["alternatives"], ["SQLite"])
        self.assertEqual(d1["source"], "agent")
        d2 = self.evolve_json("decide", "Keep provider independence", "--reason", "Model portability",
                              "--alt", "OpenAI-only", "--session", "ses_dec")
        # supersede d1
        d3 = self.evolve_json("decide", "Use SQLite with pgvector alternative", "--reason", "Simpler local setup",
                              "--supersedes", str(d1["id"]), "--session", "ses_dec")
        self.assertEqual(d3["supersedes"], d1["id"])
        active = self.evolve_json("decisions")
        active_ids = {d["id"] for d in active}
        self.assertNotIn(d1["id"], active_ids)
        self.assertIn(d2["id"], active_ids)
        self.assertIn(d3["id"], active_ids)
        all_decs = {d["id"]: d for d in self.evolve_json("decisions", "--all")}
        self.assertEqual(all_decs[d1["id"]]["status"], "superseded")
        # cannot supersede a non-active decision
        self.evolve("decide", "Again", "--supersedes", str(d1["id"]), expect=1)
        # decision-status
        rej = self.evolve_json("decision-status", str(d2["id"]), "rejected")
        self.assertEqual(rej["status"], "rejected")
        active_ids = {d["id"] for d in self.evolve_json("decisions")}
        self.assertNotIn(d2["id"], active_ids)
        # context query finds decision reasoning/alternatives among active decisions
        found = self.evolve_json("context", "--query", "SQLite pgvector")
        texts = [r["text"] for r in found["results"]]
        self.assertTrue(any("SQLite with pgvector alternative" in t for t in texts))
        # context block contains active decision only (not superseded/rejected)
        ctx = self.evolve_json("_context", "--session", "ses_dec2", "--mode", "first", "--query", "database")
        self.assertIn("Decisions:", ctx["block"])
        self.assertIn(f"Use SQLite with pgvector alternative (#{d3['id']})", ctx["block"])
        self.assertNotIn("Use PostgreSQL", ctx["block"])
        self.assertNotIn("Keep provider independence", ctx["block"])
        # events recorded
        evs = self.evolve_json("events", "--type", "decision.recorded")
        self.assertGreaterEqual(len(evs), 3)
        # secret redaction in decision text
        secret = "sk-ABCDEFGHIJKLMNOPQRSTUVWXYZ123456"
        red = self.evolve_json("decide", f"Use token {secret} for api", "--reason", "because")
        self.assertNotIn(secret, json.dumps(red))
        self.assertIn("[redacted]", red["decision"])

    def test_compaction_mode_and_state_and_trust_sources(self) -> None:
        # Session A on workstream W with an old snapshot; session B attached to W with a newer snapshot
        self.evolve_json("workstream", "create", "Memo db", "--key", "memo-db", "--objective", "DB work",
                         "--session", "ses_A")
        self.evolve_json("session", "update", "--session", "ses_A", "--objective", "Old objective",
                         "--pending", "Old pending")
        self.evolve("snapshot", "--session", "ses_A", "--json")
        self.evolve_json("workstream", "attach", "memo-db", "--session", "ses_B", "--reassign")
        self.evolve_json("session", "update", "--session", "ses_B", "--objective", "Current objective",
                         "--next", "Current next", "--pending", "Current pending")
        self.evolve("snapshot", "--session", "ses_B", "--json")
        self.evolve_json("decide", "Use PostgreSQL", "--reason", "Relational data", "--session", "ses_B")

        # compaction context must use the CURRENT session's latest snapshot (B), not another session's
        ctx = self.evolve_json("_context", "--session", "ses_B", "--mode", "compaction", "--query", "continue")
        self.assertEqual(ctx["snapshot"]["session_id"], "ses_B")
        self.assertEqual(ctx["snapshot"]["objective"], "Current objective")
        self.assertIn("Objective: Current objective", ctx["block"])
        self.assertIn("Decisions: Use PostgreSQL", ctx["block"])

        # compaction state helper includes state and active decisions
        comp = self.evolve("_compaction_state", "--session", "ses_B").stdout
        self.assertIn("[EVOLVE COMPACTION STATE]", comp)
        self.assertIn("Workstream: memo-db — DB work", comp)
        self.assertIn("Objective: Current objective", comp)
        self.assertIn("Pending: Current pending", comp)
        self.assertIn("Next: Current next", comp)
        self.assertIn("Active decisions: Use PostgreSQL", comp)
        # unknown session in an empty project -> empty
        empty_dir = Path(self.tmp.name) / "empty-proj"
        empty_dir.mkdir()
        self.assertEqual(
            self.evolve("_compaction_state", "--session", "ses_none", cwd=empty_dir).stdout.strip(), ""
        )

        # working tree drift -> trust low
        (self.work / "a.txt").write_text("dirty now\n", encoding="utf-8")
        ctx_drift = self.evolve_json("_context", "--session", "ses_B", "--mode", "compaction", "--query", "continue")
        self.assertEqual(ctx_drift["trust"]["level"], "low")
        self.assertIn("Trust: low — changed since snapshot (verify files)", ctx_drift["block"])
        self.assertIn("verify files", ctx_drift["block"])

        # same HEAD dirtiness but content changes -> fingerprint differs -> still low
        (self.work / "a.txt").write_text("dirty differently\n", encoding="utf-8")
        ctx_drift2 = self.evolve_json("_context", "--session", "ses_B", "--mode", "compaction", "--query", "continue")
        self.assertEqual(ctx_drift2["trust"]["level"], "low")
        # commit -> clean but HEAD changed -> still low
        self.git("add", "a.txt")
        self.git("commit", "-qm", "dirty commit")
        ctx_drift3 = self.evolve_json("_context", "--session", "ses_B", "--mode", "compaction", "--query", "continue")
        self.assertEqual(ctx_drift3["trust"]["level"], "low")
        # new snapshot -> high again
        self.evolve("snapshot", "--session", "ses_B", "--json")
        ctx_ok = self.evolve_json("_context", "--session", "ses_B", "--mode", "compaction", "--query", "continue")
        self.assertEqual(ctx_ok["trust"]["level"], "high")

        # snapshot itself dirty + working tree still dirty at same HEAD, but different content:
        # both fingerprints are complete and differ -> low (not "medium incomplete").
        (self.work / "a.txt").write_text("dirty one\n", encoding="utf-8")
        self.evolve("snapshot", "--session", "ses_B", "--json")
        ctx_dirty_snap = self.evolve_json("_context", "--session", "ses_B", "--mode", "compaction", "--query", "continue")
        self.assertEqual(ctx_dirty_snap["trust"]["level"], "high")
        (self.work / "a.txt").write_text("dirty two\n", encoding="utf-8")
        ctx_dirty_changed = self.evolve_json("_context", "--session", "ses_B", "--mode", "compaction", "--query", "continue")
        self.assertEqual(ctx_dirty_changed["trust"]["level"], "low")
        self.assertTrue(ctx_dirty_changed["trust"]["drift"]["git"])
        self.assertIn("fingerprint differs", ctx_dirty_changed["trust"]["detail"])
        self.assertIn("Trust: low — changed since snapshot (verify files)", ctx_dirty_changed["block"])

        # Unavailable/truncated fingerprint with both dirty stays medium (incomplete), not low.
        (self.work / "a.txt").write_text("dirty two\n", encoding="utf-8")
        conn = self.db()
        conn.execute(
            "UPDATE session_snapshots SET dirty_fingerprint_status='truncated'"
            " WHERE id=(SELECT id FROM session_snapshots WHERE session_id='ses_B' ORDER BY id DESC LIMIT 1)"
        )
        conn.commit(); conn.close()
        ctx_incomplete = self.evolve_json("_context", "--session", "ses_B", "--mode", "compaction", "--query", "continue")
        self.assertEqual(ctx_incomplete["trust"]["level"], "medium")
        self.assertIn("fingerprint", ctx_incomplete["trust"]["detail"])

    def test_rewind_drift_marks_trust_low(self) -> None:
        self.evolve_json("workstream", "create", "RW", "--key", "rw", "--objective", "Rewind test", "--session", "ses_rw")
        self.evolve("snapshot", "--session", "ses_rw", "--json")
        # create a rewind checkpoint AFTER the snapshot without changing the file (git stays clean)
        time.sleep(0.02)
        self.rewind("save", str(self.work / "a.txt"), "-m", "after snapshot")
        ctx = self.evolve_json("_context", "--session", "ses_rw2", "--mode", "first", "--query", "rw")
        self.assertTrue(ctx["attached"])
        self.assertEqual(ctx["trust"]["level"], "low")
        self.assertTrue(ctx["trust"]["drift"]["rewind"])
        self.assertIn("rewind checkpoint", ctx["block"])
        self.assertIn("Trust: low", ctx["block"])

    def test_compaction_context_reinject_and_helpers(self) -> None:
        # A session with no workstream and no data -> empty compaction context
        empty = self.evolve_json("_context", "--session", "ses_none", "--mode", "compaction")
        self.assertEqual(empty["block"], "")

    def test_context_includes_understanding_if_present(self) -> None:
        # Phase 2 tables exist in schema; verify context surfaces Shared Understanding rows when present.
        conn = ev.connect()
        ts = time.time()
        with ev.write_txn(conn):
            project = ev.ensure_project(conn, str(self.work), ts)
            conn.execute(
                "INSERT INTO project_understanding(project_id,vision,principles_json,priorities_json,current_focus,open_questions_json,version,updated_ts)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (project["id"], "Persistent memory for AI agents", json.dumps(["Local-first", "Minimal dependencies"]),
                 json.dumps(["Reliability"]), "Memory retrieval quality",
                 json.dumps([{"text": "How should experiences be validated?", "status": "open"}]), 1, ts),
            )
        conn.close()
        self.evolve_json("decide", "Local-first cache", "--reason", "Avoid cloud dependency")
        ctx = self.evolve_json("_context", "--session", "ses_u", "--mode", "first", "--query", "cache")
        self.assertIn("Understanding: vision=Persistent memory for AI agents; principles=Local-first, Minimal dependencies", ctx["block"])
        self.assertIn("Open questions: How should experiences be validated?", ctx["block"])
        res = self.evolve_json("resume", "--session", "ses_u")
        self.assertIsNotNone(res["understanding"])


class SyncOutboxTests(EvolveTestBase):
    def _enqueue(self, op_key: str, action: str, *, key: str, text: str | None, scope: str = "global",
                 project_root: str | None = None, now: float | None = None) -> None:
        conn = ev.connect()
        desired = {"key": key, "scope": scope, "project_root": project_root, "text": text}
        payload = {"lesson_id": 1, "key": key, "text": text, "scope": scope, "project_root": project_root}
        with ev.write_txn(conn):
            ev.enqueue_sync_op(conn, op_key, action, payload, desired, ts=now)
        conn.close()

    def _prefs(self) -> list[dict]:
        data = json.loads(self.memo("pref", "list", "--json", "--cwd", str(self.work)).stdout)
        return data["preferences"]

    def test_global_pref_set_applied_idempotent_and_remove(self) -> None:
        self._enqueue("lesson:1:pref_set:abc", "pref_set", key="evolve-test-rule", text="Always test changes.")
        # enqueue same op_key again -> no duplicate
        self._enqueue("lesson:1:pref_set:abc", "pref_set", key="evolve-test-rule", text="Always test changes.")
        res = self.evolve_json("sync")
        self.assertEqual(res["processed"], 1)
        self.assertEqual(res["applied"], 1)
        self.assertEqual(res["failed"], 0)
        self.assertEqual(res["ops"][0]["status"], "applied")
        prefs = [p for p in self._prefs() if p["key"] == "evolve-test-rule"]
        self.assertEqual(len(prefs), 1)
        self.assertEqual(prefs[0]["body"], "Always test changes.")
        self.assertEqual(prefs[0]["scope"], "global")
        # second sync: nothing pending
        res2 = self.evolve_json("sync")
        self.assertEqual(res2["processed"], 0)
        self.assertEqual(len([p for p in self._prefs() if p["key"] == "evolve-test-rule"]), 1)
        # check ok
        chk = self.evolve_json("sync", "--check")
        self.assertTrue(chk["ok"])
        # remove via outbox
        self._enqueue("lesson:1:pref_remove:def", "pref_remove", key="evolve-test-rule", text=None)
        res3 = self.evolve_json("sync")
        self.assertEqual(res3["applied"], 1)
        self.assertEqual([p for p in self._prefs() if p["key"] == "evolve-test-rule"], [])
        conn = self.db()
        ops = {r["op_key"]: dict(r) for r in conn.execute("SELECT * FROM sync_operations").fetchall()}
        conn.close()
        self.assertEqual(ops["lesson:1:pref_set:abc"]["status"], "applied")
        self.assertEqual(ops["lesson:1:pref_remove:def"]["status"], "applied")

    def test_failure_backoff_and_retry(self) -> None:
        self._enqueue("op:fail:1", "pref_set", key="evolve-retry", text="Retry rule")
        missing = str(self.bin_dir / "does-not-exist")
        cp = self.evolve("sync", "--json", env_extra={"MEMO_BIN": missing}, expect=1)
        out = json.loads(cp.stdout)
        self.assertEqual(out["failed"], 1)
        self.assertEqual(out["ops"][0]["status"], "failed")
        conn = self.db()
        row = conn.execute("SELECT * FROM sync_operations WHERE op_key='op:fail:1'").fetchone()
        self.assertEqual(row["status"], "failed")
        self.assertEqual(row["attempts"], 1)
        self.assertIsNotNone(row["next_retry_ts"])
        self.assertIsNotNone(row["last_error"])
        conn.close()
        # without --force the failed op is skipped while within backoff
        skipped = self.evolve_json("sync")
        self.assertEqual(skipped["processed"], 0)
        self.assertEqual(skipped["skipped"], 1)
        # after restoring memo, --force applies it
        applied = self.evolve_json("sync", "--force")
        self.assertEqual(applied["applied"], 1)
        conn = self.db()
        row = conn.execute("SELECT * FROM sync_operations WHERE op_key='op:fail:1'").fetchone()
        self.assertEqual(row["status"], "applied")
        self.assertEqual(row["attempts"], 2)
        self.assertIsNone(row["last_error"])
        conn.close()
        self.assertTrue(any(p["key"] == "evolve-retry" for p in self._prefs()))

    def test_reconciler_after_crash_and_missing_pref_remove(self) -> None:
        # Simulate crash after memo write but before Evolve ack: memo already has the desired text.
        self.memo("pref", "set", "evolve-reconciled", "Desired text", "--json")
        self._enqueue("op:reconcile:1", "pref_set", key="evolve-reconciled", text="Desired text")
        res = self.evolve_json("sync")
        self.assertEqual(res["reconciled"], 1)
        self.assertEqual(res["applied"], 0)
        conn = self.db()
        row = conn.execute("SELECT * FROM sync_operations WHERE op_key='op:reconcile:1'").fetchone()
        self.assertEqual(row["status"], "reconciled")
        self.assertIsNotNone(row["applied_ts"])
        conn.close()
        # pref_remove for a key that is already absent -> reconciled, no error
        self._enqueue("op:reconcile:remove", "pref_remove", key="evolve-not-there", text=None)
        res2 = self.evolve_json("sync")
        self.assertEqual(res2["reconciled"], 1)
        self.assertEqual(res2["failed"], 0)
        # drift check detects manual divergence
        self.memo("pref", "set", "evolve-reconciled", "Changed manually", "--json")
        chk = self.evolve("sync", "--check", "--json", expect=1)
        self.assertFalse(json.loads(chk.stdout)["ok"])
        self.assertTrue(any(d["op_key"] == "op:reconcile:1" for d in json.loads(chk.stdout)["drift"]))

    def test_project_scoped_pref_and_pref_remove_idempotence(self) -> None:
        root = str(self.work)
        self._enqueue("op:project:set", "pref_set", key="evolve-project-rule", text="Use local branch rules",
                      scope="project", project_root=root)
        res = self.evolve_json("sync")
        self.assertEqual(res["applied"], 1)
        self.memo("pref", "set", "evolve-other-project", "Other rule", "--project", "--cwd", str(self.work), "--json")
        # ensure memo pref matches desired before deleting (reconcile check)
        self.memo("pref", "remove", "evolve-other-project", "--scope", "project", "--cwd", root, "--json")
        self._enqueue("op:project:remove", "pref_remove", key="evolve-project-rule", text=None,
                      scope="project", project_root=root)
        res2 = self.evolve_json("sync")
        self.assertEqual(res2["applied"], 1)
        # verify project pref gone and global untouched
        proj_prefs = [p for p in self._prefs() if p["key"] == "evolve-project-rule"]
        self.assertEqual(proj_prefs, [])
        # simulate race: key disappears between reconcile check and CLI -> memo CLI "no active preference" is reconciled
        conn = self.db()
        with ev.write_txn(conn):
            ev.enqueue_sync_op(conn, "op:project:remove-race", "pref_remove",
                               {"key": "evolve-race", "scope": "global", "project_root": None},
                               {"key": "evolve-race", "scope": "global", "project_root": None, "text": None})
        conn.close()
        # make the pre-list say it exists? simplest: monkeypatch not needed; missing key is already reconciled path
        res3 = self.evolve_json("sync")
        self.assertEqual(res3["reconciled"], 1)


class IngestAndMaintenanceTests(EvolveTestBase):
    def test_ingest_routes_streams_dedupes_and_redacts(self) -> None:
        self.evolve_json("session", "update", "--session", "ses_ing", "--objective", "Ingest")
        secret = "sk-ABCDEFGHIJKLMNOPQRSTUVWXYZ123456"
        # need a session row for project linking; use session update already created it
        lines = [
            {"stream": "telemetry", "type": "user.message.excerpt", "ts": 1000.0, "session_id": "ses_ing",
             "source_event_id": "t1", "payload": {"excerpt": f"password: {secret}", "chars": 10}},
            {"stream": "evidence", "type": "rewind.undo", "ts": 1001.0, "session_id": "ses_ing",
             "source_event_id": "e1", "payload": {"action": "undo", "token": secret, "paths": ["a.txt"]}},
            {"stream": "telemetry", "type": "tool.completed", "ts": 1002.0, "session_id": "ses_ing",
             "source_event_id": "t2", "payload": {"tool": "edit"}},
        ]
        payload = "\n".join(json.dumps(x) for x in lines) + "\n"
        out = json.loads(self.evolve("_ingest", input_text=payload).stdout)
        self.assertEqual(out, {"telemetry": 2, "evidence": 1, "dropped": 0})
        # duplicate payload -> unique source_event_id prevents duplicates
        out2 = json.loads(self.evolve("_ingest", input_text=payload).stdout)
        self.assertEqual(out2, {"telemetry": 0, "evidence": 0, "dropped": 0})
        conn = self.db()
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM telemetry WHERE session_id='ses_ing'").fetchone()["n"], 2)
        ev_rows = conn.execute("SELECT * FROM events WHERE session_id='ses_ing' AND type='rewind.undo'").fetchall()
        self.assertEqual(len(ev_rows), 1)
        self.assertEqual(ev_rows[0]["type"], "rewind.undo")
        self.assertEqual(ev_rows[0]["project_id"] is not None, True)
        joined = ev_rows[0]["payload_json"] + "".join(
            r["payload_json"] for r in conn.execute("SELECT payload_json FROM telemetry WHERE session_id='ses_ing'").fetchall()
        )
        self.assertNotIn(secret, joined)
        self.assertIn("[redacted]", joined)
        # rewind.undo evidence also creates one unclassified automatic feedback draft (requires validation)
        draft = conn.execute("SELECT * FROM feedback WHERE session_id='ses_ing'").fetchall()
        self.assertEqual(len(draft), 1)
        self.assertEqual((draft[0]["source"], draft[0]["category"], draft[0]["signal"],
                          draft[0]["reason"], draft[0]["requires_validation"]),
                         ("auto", "unclassified", "negative", "rewind_undo", 1))
        conn.close()
        # events CLI lists only evidence, never telemetry
        evs = self.evolve_json("events", "--session", "ses_ing")
        self.assertEqual({e["type"] for e in evs}, {"rewind.undo", "feedback.recorded"})
        # invalid line is dropped without failing
        bad = json.loads(self.evolve("_ingest", input_text="{not json}\n").stdout)
        self.assertEqual(bad["dropped"], 1)

    def test_prune_retention_and_snapshot_keep(self) -> None:
        conn = ev.connect()
        # settings: keep only 2 snapshots per session, short telemetry retention
        with ev.write_txn(conn):
            ev.set_setting(conn, "snapshot.keep_per_session", 2)
            ev.set_setting(conn, "telemetry.retention_days", 14)
            ev.set_setting(conn, "events.retention_days", 365)
        conn.close()
        # Create 4 distinct recent snapshots for one session via module API
        base = time.time() - 10 * 86400
        for i in range(4):
            conn = ev.connect()
            res = ev.write_snapshot(conn, "ses_prune", str(self.work), "manual", source="user",
                                    digest={"messages": {"firstUser": f"task {i}"},
                                            "todos": [{"content": f"item {i}", "status": "pending"}]},
                                    ts=base + i)
            self.assertIsNone(res["skipped"])
            conn.close()
        # telemetry old/new + events old/new directly
        conn = ev.connect()
        now = time.time()
        with ev.write_txn(conn):
            conn.execute("INSERT INTO telemetry(ts,session_id,type,payload_json) VALUES(?,?,?,?)",
                         (now - 20 * 86400, "ses_prune", "tool.completed", "{}"))
            conn.execute("INSERT INTO telemetry(ts,session_id,type,payload_json) VALUES(?,?,?,?)",
                         (now, "ses_prune", "tool.completed", "{}"))
            conn.execute("INSERT INTO events(ts,session_id,type,payload_json,created_ts) VALUES(?,?,?,?,?)",
                         (now - 400 * 86400, "ses_prune", "rewind.undo", "{}", now - 400 * 86400))
            conn.execute("INSERT INTO events(ts,session_id,type,payload_json,created_ts) VALUES(?,?,?,?,?)",
                         (now, "ses_prune", "rewind.undo", "{}", now))
        conn.close()
        dry = self.evolve_json("prune", "--dry-run")
        self.assertEqual(dry["snapshots_deleted"], 2)
        self.assertEqual(dry["telemetry_deleted"], 1)
        self.assertEqual(dry["events_deleted"], 1)
        # dry run didn't delete
        conn = self.db()
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM session_snapshots").fetchone()["n"], 4)
        conn.close()
        out = self.evolve_json("prune")
        self.assertEqual(out["snapshots_deleted"], 2)
        conn = self.db()
        snaps = conn.execute("SELECT ts FROM session_snapshots WHERE session_id='ses_prune' ORDER BY ts DESC").fetchall()
        self.assertEqual(len(snaps), 2)
        # newest snapshot is always kept even though old
        self.assertAlmostEqual(snaps[0]["ts"], base + 3, places=3)
        self.assertEqual(conn.execute(
            "SELECT COUNT(*) AS n FROM telemetry WHERE session_id='ses_prune' AND ts < ?",
            (now - 15 * 86400,)
        ).fetchone()["n"], 0)
        self.assertEqual(conn.execute(
            "SELECT COUNT(*) AS n FROM telemetry WHERE session_id='ses_prune' AND type='tool.completed'"
        ).fetchone()["n"], 1)
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM events WHERE session_id='ses_prune'").fetchone()["n"], 1)
        conn.close()

    def test_forget_session_and_project_and_all(self) -> None:
        self.evolve_json("workstream", "create", "WS", "--key", "ws", "--objective", "Work", "--session", "ses_f1")
        self.evolve("snapshot", "--session", "ses_f1", "--json")
        self.evolve_json("decide", "Keep this decision", "--reason", "Important")
        self.evolve("_ingest", input_text=json.dumps({
            "stream": "evidence", "type": "rewind.undo", "session_id": "ses_f1",
            "source_event_id": "f1ev", "payload": {"action": "undo"}}) + "\n")
        out = self.evolve_json("forget", "--session", "ses_f1")
        self.assertGreater(out["forgot"]["sessions"], 0)
        conn = self.db()
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM sessions WHERE id='ses_f1'").fetchone()["n"], 0)
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM session_snapshots WHERE session_id='ses_f1'").fetchone()["n"], 0)
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM events WHERE session_id='ses_f1'").fetchone()["n"], 0)
        # project-scoped decisions are not removed by forgetting one session
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM decisions").fetchone()["n"], 1)
        ws = conn.execute("SELECT * FROM workstreams WHERE key='ws'").fetchone()
        self.assertIsNone(ws["last_snapshot_id"])
        conn.close()
        # forget project removes project data entirely
        out2 = self.evolve_json("forget", "--project")
        self.assertGreater(out2["forgot"]["decisions"], 0)
        conn = self.db()
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM projects").fetchone()["n"], 0)
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM workstreams").fetchone()["n"], 0)
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM decisions").fetchone()["n"], 0)
        # identity remains
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM identities").fetchone()["n"], 1)
        conn.close()
        # forget requires a selector
        self.evolve("forget", expect=1)
        # forget --all wipes and reseeds identity
        self.evolve_json("forget", "--all")
        conn = self.db()
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM identities WHERE identity_id='reio-primary'").fetchone()["n"], 1)
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM projects").fetchone()["n"], 0)
        conn.close()

    def test_export_import_roundtrip(self) -> None:
        self.evolve_json("workstream", "create", "Export WS", "--key", "export-ws", "--objective", "Export me",
                         "--session", "ses_ex")
        self.evolve_json("session", "update", "--session", "ses_ex", "--objective", "Export objective",
                         "--pending", "Pending item")
        self.evolve("snapshot", "--session", "ses_ex", "--json")
        self.evolve_json("decide", "Export decision", "--reason", "Reason", "--alt", "Alt")
        self.evolve("_ingest", input_text=json.dumps({
            "stream": "evidence", "type": "rewind.undo", "session_id": "ses_ex",
            "source_event_id": "exp-ev", "payload": {"action": "undo"}}) + "\n")
        export_file = Path(self.tmp.name) / "export.jsonl"
        cp = self.evolve("export")
        export_file.write_text(cp.stdout, encoding="utf-8")
        # import into a fresh store
        fresh_home = Path(self.tmp.name) / "fresh-home"
        fresh_home.mkdir()
        imp = self.evolve("import", str(export_file), "--json", env_extra={"EVOLVE_HOME": str(fresh_home)})
        imp_data = json.loads(imp.stdout)
        self.assertGreater(imp_data["imported"]["session_snapshots"], 0)
        res = self.evolve_json("resume", "--workstream", "export-ws", env_extra={"EVOLVE_HOME": str(fresh_home)})
        self.assertEqual(res["snapshot"]["objective"], "Export objective")
        self.assertEqual(res["snapshot"]["state"]["pending"], ["Pending item"])
        decs = self.evolve_json("decisions", env_extra={"EVOLVE_HOME": str(fresh_home)})
        self.assertEqual([d["decision"] for d in decs], ["Export decision"])
        evs = self.evolve_json("events", env_extra={"EVOLVE_HOME": str(fresh_home)})
        ev_types = {e["type"] for e in evs}
        self.assertIn("rewind.undo", ev_types)
        self.assertIn("decision.recorded", ev_types)

    def test_concurrent_snapshots_and_ingest(self) -> None:
        # Cold-start race: parallel processes create the schema (flock) and then
        # concurrently write snapshots and ingested telemetry/evidence.
        fresh_home = Path(self.tmp.name) / "concurrent-home"
        fresh_home.mkdir()
        env = {**self.env, "EVOLVE_HOME": str(fresh_home)}

        def snapshot_worker(i: int) -> int:
            digest = self.digest(f"ses_c{i}", "idle", first_user=f"concurrent task {i}")
            cp = subprocess.run(
                [sys.executable, str(EVOLVE_PY), "_snapshot", "--source", "auto", "--trigger", "idle"],
                cwd=str(self.work), input=json.dumps(digest), capture_output=True, text=True, env=env,
            )
            return cp.returncode

        def ingest_worker(i: int) -> int:
            line = json.dumps({
                "stream": "evidence", "type": "rewind.undo", "session_id": f"ses_i{i}",
                "source_event_id": f"concurrent-ev-{i}", "payload": {"action": "undo"},
            }) + "\n"
            cp = subprocess.run(
                [sys.executable, str(EVOLVE_PY), "_ingest"],
                cwd=str(self.work), input=line, capture_output=True, text=True, env=env,
            )
            return cp.returncode

        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(snapshot_worker, i) for i in range(6)]
            futures += [pool.submit(ingest_worker, i) for i in range(6)]
            codes = [f.result() for f in futures]
        self.assertEqual(codes, [0] * 12, codes)
        conn = sqlite3.connect(str(fresh_home / "evolve.db"))
        conn.row_factory = sqlite3.Row
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM session_snapshots").fetchone()["n"], 6)
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) AS n FROM events WHERE type='rewind.undo'").fetchone()["n"], 6)
            self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM feedback").fetchone()["n"], 6)
        finally:
            conn.close()

    def test_sync_warning_in_context(self) -> None:
        # pending sync operation shows a warning line in non-empty context
        conn = ev.connect()
        with ev.write_txn(conn):
            ev.enqueue_sync_op(conn, "op:pending:ctx", "pref_set",
                               {"key": "evolve-x", "text": "X", "scope": "global"},
                               {"key": "evolve-x", "text": "X", "scope": "global", "project_root": None})
        conn.close()
        self.evolve_json("workstream", "create", "Ctx", "--key", "ctx", "--objective", "Ctx", "--session", "ses_ctx_sync")
        out = self.evolve_json("_context", "--session", "ses_ctx_sync", "--mode", "first", "--query", "ctx")
        self.assertIn("Sync pending: 1 memo operation(s) need 'evolve sync'.", out["block"])


class Phase2Tests(EvolveTestBase):
    def _insert_lesson(self, conn: sqlite3.Connection, project_id: int, key: str, statement: str, ts: float,
                       *, scope: str = "project", status: str = "confirmed",
                       memo_key: str | None = None, memo_sync_state: str = "applied") -> int:
        cur = conn.execute(
            "INSERT INTO lessons(key,scope,project_id,statement,status,supporting_evidence,"
            "contradicting_evidence,distinct_tasks,distinct_sessions,distinct_projects,user_confirmations,"
            "first_seen_ts,last_seen_ts,confirmed_ts,memo_key,memo_sync_state,created_ts,updated_ts)"
            " VALUES(?,?,?,?,?,0,0,0,0,0,0,?,?,?,?,?,?,?)",
            (key, scope, project_id if scope == "project" else None, statement, status,
             ts, ts, ts if status == "confirmed" else None,
             memo_key or ("evolve-" + key), memo_sync_state, ts, ts),
        )
        lesson_id = int(cur.lastrowid)
        conn.execute(
            "INSERT INTO lesson_evidence(lesson_id,kind,effect,session_id,project_id,task_id,added_ts)"
            " VALUES(?, 'user_confirmation', 'supports', ?, ?, ?, ?)",
            (lesson_id, f"ses_{key}", project_id if scope == "project" else None, f"task_{key}", ts),
        )
        ev._recount_lesson(conn, lesson_id, ts)
        return lesson_id

    def _pref_body(self, key: str) -> str | None:
        prefs = json.loads(self.memo("pref", "list", "--json", "--cwd", str(self.work)).stdout)["preferences"]
        root = os.path.realpath(self.work)
        for p in prefs:
            if p.get("key") == key and (p.get("scope") == "global" or
                                         os.path.realpath(str(p.get("project_root") or "")) == root):
                return p.get("body")
        return None

    def test_identity_set_versions_export_and_validation(self) -> None:
        show = self.evolve_json("identity", "show")
        self.assertEqual(show["version"], 1)
        out = self.evolve_json("identity", "set", "Evolve Prime", "--owner", "reio",
                               "--property", "custom_flag=true", "--property", "note=hello",
                               "--reason", "branding")
        self.assertEqual(out["name"], "Evolve Prime")
        self.assertEqual(out["version"], 2)
        self.assertTrue(out["properties"]["custom_flag"])
        self.assertEqual(out["properties"]["note"], "hello")
        # unchanged identity set is rejected and must not bump the version
        self.evolve("identity", "set", "Evolve Prime", "--owner", "reio",
                    "--property", "custom_flag=true", "--property", "note=hello", expect=1)
        self.assertEqual(self.evolve_json("identity", "show")["version"], 2)
        # clearing a property bumps version again
        out3 = self.evolve_json("identity", "set", "--clear-property", "note")
        self.assertEqual(out3["version"], 3)
        self.assertNotIn("note", out3["properties"])
        self.assertTrue(out3["properties"]["custom_flag"])
        # bad property syntax / name
        self.evolve("identity", "set", "--property", "noequals", expect=1)
        self.evolve("identity", "set", "--property", "Bad-Name=1", expect=1)
        history = self.evolve_json("identity", "history")
        self.assertEqual([v["version"] for v in history], [3, 2, 1])
        self.assertEqual(history[0]["reason"], "identity set")
        self.assertIn("identity", history[0]["profile"])
        export = self.evolve_json("identity", "export")
        self.assertEqual(export["schema"], "evolve.identity.v1")
        self.assertEqual(export["identity"]["version"], 3)
        self.assertEqual(len(export["versions"]), 3)
        evs = self.evolve_json("events", "--type", "identity.updated")
        self.assertEqual(len(evs), 2)
        rb = self.evolve_json("rollback-profile", "1")
        self.assertTrue(rb["ok"], rb)
        self.assertEqual(rb["rolled_back_to"], 1)
        self.assertEqual(rb["version"], 4)
        self.assertEqual(rb["identity"]["name"], "Evolve")
        self.assertEqual(rb["identity"]["version"], 4)
        self.assertEqual(rb["identity"]["properties"], ev.DEFAULT_IDENTITY_PROPERTIES)
        hist_after = self.evolve_json("identity", "history")
        self.assertEqual(hist_after[0]["version"], 4)
        self.assertEqual(hist_after[0]["reason"], "rollback to v1")
        self.assertIn("identity", hist_after[0]["profile"])
        rolled = self.evolve_json("events", "--type", "profile.rolled_back")
        self.assertEqual(len(rolled), 1)
        self.assertEqual(rolled[0]["payload"]["to_version"], 1)

    def test_schema_v3_migration_enriches_initial_profile(self) -> None:
        tables = ("feedback", "lessons", "lesson_evidence", "strategies", "evaluations", "experiences")
        conn = ev.connect()
        self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 5)
        for table in tables:
            self.assertIsNotNone(conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone())
        self.assertEqual(json.loads(conn.execute(
            "SELECT profile_json FROM identity_versions WHERE version=1"
        ).fetchone()[0])["identity"]["name"], "Evolve")
        # Simulate a pre-v3 database: drop the v3/v4/v5 tables, lower user_version and reset the v1 profile.
        for table in reversed(tables):
            conn.execute(f"DROP TABLE {table}")
        conn.execute("PRAGMA user_version=2")
        conn.execute("UPDATE identity_versions SET profile_json='{\"rules\": []}' WHERE version=1")
        conn.close()
        conn2 = ev.connect()
        self.assertEqual(conn2.execute("PRAGMA user_version").fetchone()[0], 5)
        for table in tables:
            self.assertIsNotNone(conn2.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone())
        profile = json.loads(conn2.execute(
            "SELECT profile_json FROM identity_versions WHERE version=1"
        ).fetchone()[0])
        self.assertEqual(profile["identity"]["name"], "Evolve")
        self.assertEqual(profile["identity"]["properties"], ev.DEFAULT_IDENTITY_PROPERTIES)
        self.assertEqual(profile["rules"], [])
        conn2.close()
        # Simulate a v3 database without the v4/v5 tables.
        conn3 = ev.connect()
        for table in ("experiences", "evaluations", "strategies"):
            conn3.execute(f"DROP TABLE {table}")
        conn3.execute("PRAGMA user_version=3")
        conn3.close()
        conn4 = ev.connect()
        self.assertEqual(conn4.execute("PRAGMA user_version").fetchone()[0], 5)
        for table in ("strategies", "evaluations", "experiences"):
            self.assertIsNotNone(conn4.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone())
        conn4.close()
        # Simulate a v4 database without experiences.
        conn5 = ev.connect()
        conn5.execute("DROP TABLE experiences")
        conn5.execute("PRAGMA user_version=4")
        conn5.close()
        conn6 = ev.connect()
        self.assertEqual(conn6.execute("PRAGMA user_version").fetchone()[0], 5)
        self.assertIsNotNone(conn6.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='experiences'"
        ).fetchone())
        conn6.close()

    def test_understanding_cli_context_profile_history(self) -> None:
        empty = self.evolve_json("understanding", "show", cwd=self.work)
        self.assertIsNone(empty["understanding"])
        set1 = self.evolve_json(
            "understanding", "set",
            "--vision", "Persistent memory for AI agents",
            "--principle", "Local-first", "--principle", "Minimal dependencies",
            "--priority", "Reliability", "--focus", "Memory retrieval quality",
            "--question", "How should experiences be validated?",
            "--reason", "initial", cwd=self.work,
        )
        self.assertEqual(set1["version"], 1)
        u1 = set1["understanding"]
        self.assertEqual(u1["vision"], "Persistent memory for AI agents")
        self.assertEqual([x["text"] for x in u1["principles"]], ["Local-first", "Minimal dependencies"])
        self.assertEqual(u1["principles"][0]["source"], "user")
        self.assertEqual(u1["current_focus"], "Memory retrieval quality")
        self.assertEqual([x["text"] for x in u1["open_questions"]], ["How should experiences be validated?"])
        set2 = self.evolve_json("understanding", "set", "--vision", "Persistent shared memory",
                                "--focus", "", cwd=self.work)
        self.assertEqual(set2["version"], 2)
        u2 = set2["understanding"]
        self.assertEqual(u2["vision"], "Persistent shared memory")
        self.assertIsNone(u2["current_focus"])
        # unspecified fields preserved
        self.assertEqual([x["text"] for x in u2["principles"]], ["Local-first", "Minimal dependencies"])
        self.assertEqual([x["text"] for x in u2["open_questions"]], ["How should experiences be validated?"])
        shown = self.evolve_json("understanding", "show", "--history", cwd=self.work)
        self.assertEqual(len(shown["history"]), 2)
        self.assertEqual(shown["history"][0]["version"], 1)
        self.assertEqual(shown["history"][1]["snapshot"]["vision"], "Persistent shared memory")
        self.evolve("understanding", "set", cwd=self.work, expect=1)
        # context includes Understanding and open questions without other state
        ctx = self.evolve_json("_context", "--session", "ses_understanding", "--mode", "first", "--query", "memory")
        self.assertIn("Understanding: vision=Persistent shared memory; principles=Local-first, Minimal dependencies; "
                      "priorities=Reliability", ctx["block"])
        self.assertIn("Open questions: How should experiences be validated?", ctx["block"])
        prof = self.evolve_json("profile", cwd=self.work)
        self.assertEqual(prof["understanding"]["version"], 2)
        self.assertEqual(prof["identity"]["identity_id"], "reio-primary")
        self.assertEqual(prof["preferences"]["source"], "memo")
        self.assertEqual(prof["preferences"]["preferences"], [])
        self.assertTrue(prof["learning_enabled"])
        evs = self.evolve_json("events", "--type", "understanding.updated")
        self.assertEqual(len(evs), 2)
        # profile must stay usable when memo is unavailable, reporting the error honestly.
        missing = str(self.bin_dir / "no-such-memo")
        prof_fail = self.evolve_json("profile", cwd=self.work, env_extra={"MEMO_BIN": missing})
        self.assertEqual(prof_fail["preferences"]["source"], "memo")
        self.assertIn("error", prof_fail["preferences"])
        self.assertNotIn("preferences", prof_fail["preferences"])
        human = self.evolve("profile", cwd=self.work, env_extra={"MEMO_BIN": missing})
        self.assertIn("Memo preferences: unavailable", human.stdout)

    def test_learning_and_disable_project_gate_context_snapshot_compaction_ingest(self) -> None:
        self.evolve_json("workstream", "create", "Gate WS", "--key", "gate",
                         "--objective", "Gate work", "--session", "ses_gate")
        base = self.evolve_json("_context", "--session", "ses_base", "--mode", "first", "--query", "gate")
        self.assertTrue(base["attached"])
        self.assertIn("Workstream: gate", base["block"])
        # learning on/off
        self.assertEqual(self.evolve_json("learning", "off")["learning_enabled"], False)
        self.assertEqual(self.evolve_json("status")["learning_enabled"], False)
        self.assertEqual(self.evolve_json("learning", "on")["learning_enabled"], True)
        # disable project
        dis = self.evolve_json("disable", "--project")
        self.assertTrue(dis["disabled"])
        self.assertTrue(dis["project_disabled"])
        self.assertTrue(self.evolve_json("status")["project_disabled"])
        # context is skipped and does not create session/telemetry
        ctx = self.evolve_json("_context", "--session", "ses_disabled", "--mode", "first", "--query", "gate")
        self.assertEqual(ctx["block"], "")
        self.assertTrue(ctx.get("disabled"))
        conn = self.db()
        self.assertIsNone(conn.execute("SELECT id FROM sessions WHERE id='ses_disabled'").fetchone())
        tel_before = conn.execute("SELECT COUNT(*) AS n FROM telemetry").fetchone()["n"]
        conn.close()
        # snapshots skipped (plugin and manual CLI)
        digest = self.digest("ses_disabled", "execution", first_user="should not persist")
        snap_out = self.plugin_snapshot(digest)
        self.assertEqual(snap_out["skipped"], "disabled")
        self.assertIsNone(snap_out["snapshot_id"])
        manual = self.evolve_json("snapshot", "--session", "ses_disabled")
        self.assertEqual(manual["skipped"], "disabled")
        manual_h = self.evolve("snapshot", "--session", "ses_disabled")
        self.assertIn("tracking disabled", manual_h.stdout)
        # compaction state empty
        self.assertEqual(self.evolve("_compaction_state", "--session", "ses_gate").stdout.strip(), "")
        self.assertIsNone(self.db().execute("SELECT id FROM session_snapshots WHERE session_id='ses_disabled'").fetchone())
        # ingest drops telemetry and evidence for a disabled project
        lines = [
            {"stream": "telemetry", "type": "tool.completed", "session_id": "ses_gate",
             "source_event_id": "dis_t1", "payload": {"tool": "edit"}},
            {"stream": "evidence", "type": "rewind.undo", "session_id": "ses_gate",
             "source_event_id": "dis_e1", "payload": {"action": "undo"}},
        ]
        ing = json.loads(self.evolve("_ingest", input_text="\n".join(json.dumps(x) for x in lines)).stdout)
        self.assertEqual(ing, {"telemetry": 0, "evidence": 0, "dropped": 0})
        conn = self.db()
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM telemetry").fetchone()["n"], tel_before)
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM events WHERE source_event_id='dis_e1'").fetchone()["n"], 0)
        conn.close()
        # enable project restores context and snapshots
        en = self.evolve_json("enable", "--project")
        self.assertFalse(en["project_disabled"])
        after = self.evolve_json("_context", "--session", "ses_after", "--mode", "first", "--query", "gate")
        self.assertTrue(after["attached"])
        self.assertIn("Workstream: gate", after["block"])
        snap_ok = self.plugin_snapshot(self.digest("ses_after", "execution", first_user="after enable"))
        self.assertIsNone(snap_ok["skipped"])
        self.assertGreater(snap_ok["snapshot_id"], 0)
        # global disable/enable in a separate project root (no project-level override)
        other = self.root / "other-work"
        other.mkdir()
        gd = self.evolve_json("disable", cwd=other)
        self.assertEqual(gd["scope"], "global")
        self.assertTrue(self.evolve_json("status", cwd=other)["project_disabled"])
        self.evolve_json("enable", cwd=other)
        self.assertFalse(self.evolve_json("status", cwd=other)["project_disabled"])

    def test_rollback_profile_restores_rules_through_memo_outbox(self) -> None:
        conn = ev.connect()
        root = str(self.work)
        ts0 = time.time() - 500
        with ev.write_txn(conn):
            project = ev.ensure_project(conn, root, ts0)
            pid = int(project["id"])
            l1 = self._insert_lesson(conn, pid, "coding.rule-one", "Rule one", ts0 + 1,
                                     memo_key="evolve-coding.rule-one")
            self.assertEqual(ev._snapshot_identity_version(conn, "lesson confirmed", ts=ts0 + 2), 2)
            l2 = self._insert_lesson(conn, pid, "coding.rule-two", "Rule two", ts0 + 3,
                                     memo_key="evolve-coding.rule-two")
            self.assertEqual(ev._snapshot_identity_version(conn, "lesson confirmed", ts=ts0 + 4), 3)
            conn.execute("UPDATE lessons SET statement=? WHERE id=?", ("Rule one updated", l1))
            self.assertEqual(ev._snapshot_identity_version(conn, "lesson updated", ts=ts0 + 5), 4)
        conn.close()
        # Current memo state matches v4.
        self.memo("pref", "set", "evolve-coding.rule-one", "Rule one updated", "--project",
                  "--cwd", root, "--json")
        self.memo("pref", "set", "evolve-coding.rule-two", "Rule two", "--project",
                  "--cwd", root, "--json")
        # Roll back to v3: Rule one's statement is restored; Rule two unchanged; no ops needed for it.
        rb = self.evolve_json("rollback-profile", "3", cwd=self.work)
        self.assertTrue(rb["ok"], rb)
        self.assertEqual(rb["version"], 5)
        self.assertEqual(rb["rolled_back_to"], 3)
        self.assertEqual(rb["restored"], [l1])
        self.assertEqual(rb["reverted"], [])
        self.assertEqual(self._pref_body("evolve-coding.rule-one"), "Rule one")
        self.assertEqual(self._pref_body("evolve-coding.rule-two"), "Rule two")
        conn = self.db()
        lrow = conn.execute("SELECT * FROM lessons WHERE id=?", (l1,)).fetchone()
        self.assertEqual(lrow["statement"], "Rule one")
        self.assertEqual(lrow["status"], "confirmed")
        self.assertEqual(lrow["memo_sync_state"], "applied")
        self.assertEqual(conn.execute("SELECT MAX(version) AS v FROM identity_versions").fetchone()["v"], 5)
        self.assertIn("rollback to v3", conn.execute("SELECT reason FROM identity_versions WHERE version=5").fetchone()["reason"])
        self.assertGreaterEqual(conn.execute("SELECT COUNT(*) AS n FROM events WHERE type='profile.rolled_back'").fetchone()["n"], 1)
        conn.close()
        # Roll back further to v2: Rule two existed only in v3 -> candidate + memo pref removed.
        rb2 = self.evolve_json("rollback-profile", "2", cwd=self.work)
        self.assertTrue(rb2["ok"], rb2)
        self.assertEqual(rb2["version"], 6)
        self.assertEqual(rb2["reverted"], [l2])
        self.assertEqual(rb2["restored"], [])
        self.assertEqual(self._pref_body("evolve-coding.rule-one"), "Rule one")
        self.assertIsNone(self._pref_body("evolve-coding.rule-two"))
        conn = self.db()
        l2row = conn.execute("SELECT * FROM lessons WHERE id=?", (l2,)).fetchone()
        self.assertEqual(l2row["status"], "candidate")
        self.assertIsNone(l2row["memo_key"])
        self.assertEqual(l2row["memo_sync_state"], "applied")
        conn.close()
        # Unknown version is an error.
        self.evolve("rollback-profile", "999", expect=1)

    def test_rollback_profile_sync_failure_and_recovery(self) -> None:
        conn = ev.connect()
        root = str(self.work)
        ts0 = time.time() - 100
        with ev.write_txn(conn):
            project = ev.ensure_project(conn, root, ts0)
            pid = int(project["id"])
            lid = self._insert_lesson(conn, pid, "coding.fail-rule", "Old rule", ts0 + 1,
                                      memo_key="evolve-coding.fail-rule")
            self.assertEqual(ev._snapshot_identity_version(conn, "lesson confirmed", ts=ts0 + 2), 2)
            conn.execute("UPDATE lessons SET statement=? WHERE id=?", ("New rule", lid))
            self.assertEqual(ev._snapshot_identity_version(conn, "lesson updated", ts=ts0 + 3), 3)
        conn.close()
        self.memo("pref", "set", "evolve-coding.fail-rule", "New rule", "--project",
                  "--cwd", root, "--json")
        missing = str(self.bin_dir / "no-such-memo")
        cp = self.evolve("rollback-profile", "2", "--json", cwd=self.work,
                         env_extra={"MEMO_BIN": missing}, expect=1)
        res = json.loads(cp.stdout)
        self.assertFalse(res["ok"])
        self.assertEqual(res["sync"]["failed"], 1)
        self.assertEqual(res["version"], 4)
        conn = self.db()
        row = conn.execute("SELECT statement, status, memo_sync_state FROM lessons WHERE id=?", (lid,)).fetchone()
        self.assertEqual(row["statement"], "Old rule")
        self.assertEqual(row["memo_sync_state"], "failed")
        op = conn.execute("SELECT status FROM sync_operations ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual(op["status"], "failed")
        conn.close()
        # Retry with working memo -> applied and lesson state updated.
        applied = self.evolve_json("sync", "--force", cwd=self.work)
        self.assertEqual(applied["applied"], 1)
        self.assertEqual(self._pref_body("evolve-coding.fail-rule"), "Old rule")
        conn = self.db()
        self.assertEqual(conn.execute("SELECT memo_sync_state FROM lessons WHERE id=?", (lid,)).fetchone()["memo_sync_state"],
                         "applied")
        conn.close()

    def test_forget_cleans_lessons_feedback_and_recounts(self) -> None:
        conn = ev.connect()
        root = str(self.work)
        now = time.time() - 50
        with ev.write_txn(conn):
            project = ev.ensure_project(conn, root, now)
            pid = int(project["id"])
            cur = conn.execute(
                "INSERT INTO feedback(ts,session_id,project_id,source,category,signal,reason,summary,created_ts)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (now, "ses_fb1", pid, "agent", "coding", "negative", "too-complex", "too complex", now),
            )
            fid = int(cur.lastrowid)
            lid = self._insert_lesson(conn, pid, "coding.focus", "Focused changes", now,
                                      memo_key="evolve-coding.focus")
            # Replace the default user_confirmation evidence with two project evidences: one tied to ses_fb1.
            conn.execute("DELETE FROM lesson_evidence WHERE lesson_id=?", (lid,))
            conn.execute(
                "INSERT INTO lesson_evidence(lesson_id,kind,feedback_id,effect,task_id,session_id,project_id,added_ts)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (lid, "feedback", fid, "supports", "task_a", "ses_fb1", pid, now),
            )
            eid = ev.insert_event(conn, "rewind.undo", {"action": "undo"}, session_id="ses_fb2",
                                  project_id=pid, ts=now + 1)
            conn.execute(
                "INSERT INTO lesson_evidence(lesson_id,kind,event_id,effect,task_id,session_id,project_id,added_ts)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (lid, "event", eid, "supports", "task_b", "ses_fb2", pid, now + 1),
            )
            eid_fb1 = ev.insert_event(conn, "rewind.undo", {"action": "restore"}, session_id="ses_fb1",
                                      project_id=pid, ts=now + 2)
            conn.execute(
                "INSERT INTO lesson_evidence(lesson_id,kind,event_id,effect,task_id,session_id,project_id,added_ts)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (lid, "event", eid_fb1, "supports", "task_c", None, pid, now + 2),
            )
            ev._recount_lesson(conn, lid, now + 3)
            row = conn.execute("SELECT * FROM lessons WHERE id=?", (lid,)).fetchone()
            self.assertEqual((row["supporting_evidence"], row["distinct_tasks"], row["distinct_sessions"]), (3, 3, 2))
        conn.close()
        out = self.evolve_json("forget", "--session", "ses_fb1", cwd=self.work)
        self.assertGreaterEqual(out["forgot"].get("feedback", 0), 1)
        conn = self.db()
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM feedback WHERE session_id='ses_fb1'").fetchone()["n"], 0)
        row = conn.execute("SELECT * FROM lessons WHERE id=?", (lid,)).fetchone()
        self.assertEqual(row["supporting_evidence"], 1)
        self.assertEqual(row["distinct_tasks"], 1)
        self.assertEqual(row["distinct_sessions"], 1)
        conn.close()
        # Project forget removes the rest of the lessons too.
        pout = self.evolve_json("forget", "--project", cwd=self.work)
        self.assertGreaterEqual(pout["forgot"].get("lessons", 0), 1)
        conn = self.db()
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM lessons WHERE project_id=?", (pid,)).fetchone()["n"], 0)
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM lesson_evidence").fetchone()["n"], 0)
        conn.close()

    def test_export_import_phase2_tables(self) -> None:
        self.evolve_json("understanding", "set", "--vision", "Export vision",
                         "--principle", "Local-first", cwd=self.work)
        conn = ev.connect()
        now = time.time() - 20
        with ev.write_txn(conn):
            project = ev.ensure_project(conn, str(self.work), now)
            pid = int(project["id"])
            lid = self._insert_lesson(conn, pid, "coding.export", "Export rule", now,
                                      memo_key="evolve-coding.export")
            cur = conn.execute(
                "INSERT INTO feedback(ts,session_id,project_id,source,category,signal,reason,summary,created_ts)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (now, "ses_exp_fb", pid, "agent", "coding", "negative", "reason", "summary", now),
            )
            fid = int(cur.lastrowid)
            conn.execute(
                "INSERT INTO lesson_evidence(lesson_id,kind,feedback_id,effect,task_id,session_id,project_id,added_ts)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (lid, "feedback", fid, "supports", "task_exp", "ses_exp_fb", pid, now),
            )
            ev._recount_lesson(conn, lid, now)
        conn.close()
        file_path = self.root / "phase2-export.jsonl"
        cp = self.evolve("export", cwd=self.work)
        file_path.write_text(cp.stdout, encoding="utf-8")
        fresh = self.root / "fresh-phase2"
        fresh.mkdir()
        self.evolve("import", str(file_path), "--json", env_extra={"EVOLVE_HOME": str(fresh)})
        conn2 = sqlite3.connect(str(fresh / "evolve.db"))
        conn2.row_factory = sqlite3.Row
        self.assertEqual(conn2.execute("SELECT COUNT(*) AS n FROM lessons").fetchone()["n"], 1)
        self.assertEqual(conn2.execute("SELECT COUNT(*) AS n FROM feedback").fetchone()["n"], 1)
        self.assertEqual(conn2.execute("SELECT COUNT(*) AS n FROM lesson_evidence").fetchone()["n"], 2)
        self.assertEqual(conn2.execute("SELECT vision FROM project_understanding").fetchone()["vision"], "Export vision")
        conn2.close()
        prof = self.evolve_json("profile", cwd=self.work, env_extra={"EVOLVE_HOME": str(fresh)})
        self.assertEqual(len(prof["lessons"]["confirmed"]), 1)
        self.assertEqual(prof["understanding"]["vision"], "Export vision")


class Phase3Tests(EvolveTestBase):
    def _session(self, sid: str, cwd: Path | None = None) -> None:
        self.evolve_json("session", "update", "--session", sid, "--objective", f"Task {sid}", cwd=cwd)

    def _fb(self, *, category: str, reason: str, session: str | None = None, task_id: str | None = None,
            signal: str = "negative", summary: str | None = None, source: str = "agent",
            lesson: int | None = None, effect: str | None = None, cwd: Path | None = None) -> dict:
        args = ["feedback", "add", "--category", category, "--signal", signal, "--reason", reason,
                "--source", source]
        if session:
            args += ["--session", session]
        if task_id:
            args += ["--task-id", task_id]
        if summary is not None:
            args += ["--summary", summary]
        if lesson is not None:
            args += ["--lesson", str(lesson)]
        if effect is not None:
            args += ["--effect", effect]
        return self.evolve_json(*args, cwd=cwd)

    def _pref_body(self, key: str, cwd: Path | None = None) -> str | None:
        work = str(cwd or self.work)
        prefs = json.loads(self.memo("pref", "list", "--json", "--cwd", work).stdout)["preferences"]
        root = os.path.realpath(work)
        for p in prefs:
            if p.get("key") == key and (p.get("scope") == "global" or
                                         os.path.realpath(str(p.get("project_root") or "")) == root):
                return p.get("body")
        return None

    def _candidate(self, key: str, *, category: str, reason: str, summary: str,
                   project_cwd: Path | None = None, prefix: str = "cand") -> int:
        cwd = project_cwd or self.work
        self._fb(category=category, reason=reason, session=f"ses_{prefix}_1", task_id=f"{prefix}_t1",
                 summary=summary, cwd=cwd)
        self._fb(category=category, reason=reason, session=f"ses_{prefix}_2", task_id=f"{prefix}_t2",
                 summary=summary, cwd=cwd)
        out = self.evolve_json("reflect", "--session", f"ses_{prefix}_2", "--cwd", str(cwd), "--json")
        for c in out["created"]:
            if c["key"] == key and (project_cwd is not None or c["scope"] == "project"):
                return int(c["id"])
        raise AssertionError(f"candidate {key} not created: {out}")

    def _seed_lesson(self, conn: sqlite3.Connection, project_id: int | None, key: str, statement: str,
                     status: str, *, scope: str = "project", ts: float | None = None) -> int:
        ts = ts if ts is not None else time.time() - 10
        cur = conn.execute(
            "INSERT INTO lessons(key,scope,project_id,statement,status,first_seen_ts,last_seen_ts,"
            "confirmed_ts,rejected_ts,reject_reason,created_ts,updated_ts)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (key, scope, project_id if scope == "project" else None, statement, status, ts, ts,
             ts if status == "confirmed" else None, ts if status == "rejected" else None,
             "rejected" if status == "rejected" else None, ts, ts),
        )
        return int(cur.lastrowid)

    def test_feedback_add_list_redaction_and_automatic_rewind_draft(self) -> None:
        secret = "sk-ABCDEFGHIJKLMNOPQRSTUVWXYZ123456"
        out = self._fb(category="scope_selection", reason="minimal-change", session="ses_fb1",
                       task_id="task_fb1", summary=f"Prefer small diffs with password: {secret}")
        self.assertEqual(out["source"], "agent")
        self.assertEqual(out["key"], "scope_selection.minimal-change")
        self.assertEqual(out["requires_validation"], 1)
        self.assertNotIn(secret, out["summary"])
        self.assertIn("[redacted]", out["summary"])
        # validation errors
        self.evolve("feedback", "add", "--category", "bogus", "--signal", "negative", "--reason", "x", expect=1)
        self.evolve("feedback", "add", "--category", "other", "--signal", "maybe", "--reason", "x", expect=1)
        self.evolve("feedback", "add", "--category", "other", "--signal", "negative", "--reason", "!!!", expect=1)
        self.evolve("feedback", "add", "--category", "other", "--signal", "negative", "--reason", "x",
                    "--effect", "supports", expect=1)
        self.evolve("feedback", "add", "--category", "other", "--signal", "negative", "--reason", "x",
                    "--lesson", "999", "--effect", "supports", expect=1)
        listed = self.evolve_json("feedback", "list", "--session", "ses_fb1")
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["id"], out["id"])
        # automatic rewind.undo draft is unclassified, requires validation, idempotent on re-ingest
        ev_id = "auto_rw_1"
        payload = json.dumps({
            "stream": "evidence", "type": "rewind.undo", "ts": time.time(),
            "session_id": "ses_fb1", "source_event_id": ev_id,
            "payload": {"action": "undo", "paths": ["a.txt"], "token": secret},
        }) + "\n"
        ing = json.loads(self.evolve("_ingest", input_text=payload).stdout)
        self.assertEqual(ing, {"telemetry": 0, "evidence": 1, "dropped": 0})
        ing2 = json.loads(self.evolve("_ingest", input_text=payload).stdout)
        self.assertEqual(ing2, {"telemetry": 0, "evidence": 0, "dropped": 0})
        conn = self.db()
        rows = conn.execute("SELECT * FROM feedback WHERE session_id='ses_fb1' ORDER BY id").fetchall()
        self.assertEqual(len(rows), 2)
        draft = rows[1]
        self.assertEqual((draft["source"], draft["category"], draft["signal"], draft["reason"],
                          draft["requires_validation"]), ("auto", "unclassified", "negative", "rewind_undo", 1))
        self.assertEqual(draft["target_event_id"], int(conn.execute(
            "SELECT id FROM events WHERE source_event_id=?", (ev_id,)).fetchone()["id"]))
        self.assertEqual(draft["task_id"], "ses_fb1")
        evs = conn.execute("SELECT type FROM events WHERE session_id='ses_fb1'").fetchall()
        self.assertIn("feedback.recorded", {e["type"] for e in evs})
        conn.close()

    def test_reflect_recurrence_scope_auto_and_rejected(self) -> None:
        self._session("s1"); self._session("s2"); self._session("s3")
        # same task in two sessions: distinct_tasks=1 -> no candidate
        self._fb(category="implementation_style", reason="minimal-change", session="s1", task_id="T1",
                 summary="Prefer minimal changes")
        self._fb(category="implementation_style", reason="minimal-change", session="s2", task_id="T1",
                 summary="Prefer minimal changes")
        r0 = self.evolve_json("reflect", "--session", "s2", "--cwd", str(self.work), "--json")
        self.assertEqual(r0["created"], [])
        conn = self.db()
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM lessons").fetchone()["n"], 0)
        conn.close()
        # second distinct task satisfies recurrence -> candidate
        self._fb(category="implementation_style", reason="minimal-change", session="s3", task_id="T2",
                 summary="Prefer minimal changes")
        r1 = self.evolve_json("reflect", "--session", "s3", "--cwd", str(self.work), "--json")
        self.assertEqual(len(r1["created"]), 1)
        cand = r1["created"][0]
        lid = int(cand["id"])
        self.assertEqual(cand["key"], "implementation_style.minimal-change")
        self.assertEqual(cand["scope"], "project")
        show = self.evolve_json("learn", "show", str(lid))
        l = show["lesson"]
        self.assertEqual(l["status"], "candidate")
        self.assertEqual((l["supporting_evidence"], l["contradicting_evidence"], l["distinct_tasks"],
                          l["distinct_sessions"], l["distinct_projects"]), (3, 0, 2, 3, 1))
        self.assertEqual(len(show["evidence"]), 3)
        self.assertEqual(l["statement"], "Prefer minimal changes")
        evs = self.evolve_json("events", "--type", "lesson.candidate_created")
        self.assertEqual(len(evs), 1)
        # idempotent second run
        r1b = self.evolve_json("reflect", "--session", "s3", "--cwd", str(self.work), "--json")
        self.assertEqual(r1b["created"], [])
        self.assertEqual(r1b["evidence_added"], 0)
        # auto/unclassified feedback never creates a lesson
        self._fb(category="unclassified", reason="auto-only", session="s1", task_id="A1", source="auto")
        self._fb(category="unclassified", reason="auto-only", session="s2", task_id="A2", source="auto")
        self._fb(category="workflow", reason="auto-mislabeled", session="s2", task_id="A3", source="auto")
        self._fb(category="workflow", reason="auto-mislabeled", session="s3", task_id="A4", source="agent")
        r_auto = self.evolve_json("reflect", "--session", "s3", "--cwd", str(self.work), "--json")
        self.assertEqual(r_auto["created"], [])
        conn = self.db()
        self.assertEqual(conn.execute(
            "SELECT COUNT(*) AS n FROM lessons WHERE key IN ('unclassified.auto-only','workflow.auto-mislabeled')"
        ).fetchone()["n"], 0)
        conn.close()
        # another project with the same key gets its own project-scoped lesson
        other = self.root / "project-b"
        other.mkdir()
        self._fb(category="implementation_style", reason="minimal-change", session="b1", task_id="TB1",
                 summary="Prefer minimal changes in B", cwd=other)
        self._fb(category="implementation_style", reason="minimal-change", session="b2", task_id="TB2",
                 summary="Prefer minimal changes in B", cwd=other)
        rB = self.evolve_json("reflect", "--session", "b2", "--cwd", str(other), "--json")
        b_created = [c for c in rB["created"] if c["key"] == "implementation_style.minimal-change"]
        self.assertEqual(len(b_created), 1)
        self.assertEqual(b_created[0]["scope"], "project")
        # global reflect across projects creates a global lesson with the same key (project + global coexist)
        rG = self.evolve_json("reflect", "--json")
        g_created = [c for c in rG["created"] if c["key"] == "implementation_style.minimal-change"]
        self.assertEqual(len(g_created), 1)
        self.assertEqual(g_created[0]["scope"], "global")
        conn = self.db()
        same_key = conn.execute(
            "SELECT scope, project_id, status FROM lessons WHERE key='implementation_style.minimal-change'"
            " ORDER BY id").fetchall()
        self.assertEqual(len(same_key), 3)
        self.assertEqual([r["scope"] for r in same_key].count("global"), 1)
        self.assertEqual(len({r["project_id"] for r in same_key if r["scope"] == "project"}), 2)
        conn.close()
        # rejected lesson is not automatically re-proposed, unless new user feedback arrives after rejection
        reject_id = self._candidate("verification.verify-tests", category="verification", reason="verify-tests",
                                    summary="Run tests before claiming done", prefix="rej")
        out_rej = self.evolve_json("learn", "reject", str(reject_id), "--reason", "not useful")
        self.assertTrue(out_rej["ok"])
        self.assertFalse(out_rej["had_memo_pref"])
        self._fb(category="verification", reason="verify-tests", session="v3", task_id="V3",
                 summary="Run tests before claiming done")
        self._fb(category="verification", reason="verify-tests", session="v4", task_id="V4",
                 summary="Run tests before claiming done")
        r_skip = self.evolve_json("reflect", "--session", "v4", "--cwd", str(self.work), "--json")
        self.assertGreaterEqual(r_skip["skipped_rejected"], 1)
        self.assertEqual(r_skip["created"], [])
        time.sleep(0.02)
        self._fb(category="verification", reason="verify-tests", session="v5", task_id="V5",
                 summary="Run tests before claiming done", source="user")
        self._fb(category="verification", reason="verify-tests", session="v6", task_id="V6",
                 summary="Run tests before claiming done", source="user")
        r_new = self.evolve_json("reflect", "--session", "v6", "--cwd", str(self.work), "--json")
        self.assertEqual(len(r_new["created"]), 1)
        self.assertEqual(r_new["created"][0]["key"], "verification.verify-tests")
        conn = self.db()
        self.assertEqual(conn.execute(
            "SELECT COUNT(*) AS n FROM lessons WHERE key='verification.verify-tests' AND project_id IS NOT NULL"
        ).fetchone()["n"], 2)
        conn.close()

    def test_confirm_dispute_context_reject_and_sync_failure(self) -> None:
        lid = self._candidate("scope_selection.scoped-changes", category="scope_selection",
                              reason="scoped-changes", summary="Prefer scoped changes", prefix="sel")
        cands = self.evolve_json("learn", "candidates")
        self.assertIn(lid, [c["id"] for c in cands])
        conf = self.evolve_json("learn", "confirm", str(lid))
        self.assertTrue(conf["ok"])
        self.assertEqual(conf["lesson"]["status"], "confirmed")
        self.assertEqual(conf["lesson"]["memo_key"], "evolve-scope_selection.scoped-changes")
        self.assertEqual(conf["lesson"]["memo_sync_state"], "applied")
        self.assertEqual(conf["lesson"]["user_confirmations"], 1)
        self.assertIsNotNone(conf["lesson"]["last_validated_ts"])
        self.assertEqual(conf["identity_version"], 2)
        self.assertEqual(self._pref_body("evolve-scope_selection.scoped-changes"), "Prefer scoped changes")
        conn = self.db()
        ident = conn.execute("SELECT version FROM identities WHERE identity_id='reio-primary'").fetchone()
        self.assertEqual(ident["version"], 2)
        profile = json.loads(conn.execute(
            "SELECT profile_json FROM identity_versions WHERE version=2").fetchone()[0])
        self.assertIn("scope_selection.scoped-changes", [r["key"] for r in profile["rules"]])
        conn.close()
        # context shows confirmed lesson
        ctx = self.evolve_json("_context", "--session", "ses_ctx_1", "--mode", "first", "--query", "scoped")
        self.assertIn("Confirmed lessons: Prefer scoped changes", ctx["block"])
        self.assertEqual(ctx["lessons"]["confirmed"][0]["id"], lid)
        # contradicting evidence -> disputed, memo pref untouched
        contra = self._fb(category="scope_selection", reason="scoped-changes", session="ses_ctx_contra",
                          task_id="contra1", summary="Over-scoped change", lesson=lid, effect="contradicts")
        self.assertTrue(contra["disputed"])
        show = self.evolve_json("learn", "show", str(lid))
        self.assertEqual(show["lesson"]["status"], "disputed")
        self.assertEqual(show["lesson"]["contradicting_evidence"], 1)
        self.assertEqual(show["lesson"]["supporting_evidence"], 2)
        self.assertEqual(show["lesson"]["memo_sync_state"], "applied")
        self.assertEqual(self._pref_body("evolve-scope_selection.scoped-changes"), "Prefer scoped changes")
        self.assertEqual(len(self.evolve_json("events", "--type", "lesson.disputed")), 1)
        ctx2 = self.evolve_json("_context", "--session", "ses_ctx_2", "--mode", "first", "--query", "scoped")
        self.assertIn(f"Disputed lesson #{lid} — review (evolve learn show {lid})", ctx2["block"])
        self.assertNotIn("Confirmed lessons: Prefer scoped changes", ctx2["block"])
        # disputed confirm requires --statement
        self.evolve("learn", "confirm", str(lid), expect=1)
        conf2 = self.evolve_json("learn", "confirm", str(lid), "--statement", "Prefer scoped changes; avoid scope creep")
        self.assertTrue(conf2["ok"])
        self.assertEqual(conf2["lesson"]["status"], "confirmed")
        self.assertEqual(conf2["lesson"]["statement"], "Prefer scoped changes; avoid scope creep")
        self.assertEqual(conf2["lesson"]["user_confirmations"], 1)
        self.assertEqual(self._pref_body("evolve-scope_selection.scoped-changes"),
                         "Prefer scoped changes; avoid scope creep")
        ctx3 = self.evolve_json("_context", "--session", "ses_ctx_3", "--mode", "first", "--query", "scoped")
        self.assertIn("Confirmed lessons: Prefer scoped changes; avoid scope creep", ctx3["block"])
        self.assertNotIn("Disputed lesson", ctx3["block"])
        # reject a candidate: no pref_remove op
        cand2 = self._candidate("tool_use.avoid-redundant-searches", category="tool_use",
                                reason="avoid-redundant-searches", summary="Avoid redundant searches", prefix="rej2")
        conn = self.db()
        ops_before = conn.execute("SELECT COUNT(*) AS n FROM sync_operations").fetchone()["n"]
        conn.close()
        rej2 = self.evolve_json("learn", "reject", str(cand2), "--reason", "not useful")
        self.assertTrue(rej2["ok"])
        self.assertFalse(rej2["had_memo_pref"])
        self.assertEqual(rej2["lesson"]["status"], "rejected")
        conn = self.db()
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM sync_operations").fetchone()["n"], ops_before)
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM lesson_evidence WHERE lesson_id=?",
                                      (cand2,)).fetchone()["n"], 2)
        conn.close()
        # reject a confirmed lesson -> pref_remove through outbox
        key3 = "communication.ask-before-assume"
        cand3 = self._candidate(key3, category="communication", reason="ask-before-assume",
                                summary="Ask before assuming", prefix="confrej")
        conf3 = self.evolve_json("learn", "confirm", str(cand3))
        self.assertTrue(conf3["ok"])
        self.assertEqual(self._pref_body("evolve-" + key3), "Ask before assuming")
        rej3 = self.evolve_json("learn", "reject", str(cand3), "--reason", "context dependent")
        self.assertTrue(rej3["ok"])
        self.assertTrue(rej3["had_memo_pref"])
        self.assertEqual(rej3["lesson"]["status"], "rejected")
        self.assertEqual(rej3["lesson"]["memo_sync_state"], "applied")
        self.assertIsNone(self._pref_body("evolve-" + key3))
        # confirm with broken memo -> exit 1, local confirmation kept, later sync repairs
        key4 = "verification.run-tests"
        cand4 = self._candidate(key4, category="verification", reason="run-tests",
                                summary="Run tests before done", prefix="syncfail")
        missing = str(self.bin_dir / "no-such-memo")
        cp = self.evolve("learn", "confirm", str(cand4), "--json", cwd=self.work,
                         env_extra={"MEMO_BIN": missing}, expect=1)
        failed = json.loads(cp.stdout)
        self.assertFalse(failed["ok"])
        self.assertEqual(failed["sync"]["failed"], 1)
        self.assertEqual(failed["lesson"]["status"], "confirmed")
        self.assertEqual(failed["lesson"]["memo_sync_state"], "failed")
        applied = self.evolve_json("sync", "--force", cwd=self.work)
        self.assertEqual(applied["applied"], 1)
        self.assertEqual(self._pref_body("evolve-" + key4), "Run tests before done")
        conn = self.db()
        self.assertEqual(conn.execute("SELECT memo_sync_state FROM lessons WHERE id=?", (cand4,)).fetchone()[0],
                         "applied")
        conn.close()
        # forget --project removes project lessons' memo prefs through the outbox and deletes the project
        self.assertEqual(self._pref_body("evolve-" + key4), "Run tests before done")
        forgotten = self.evolve_json("forget", "--project", cwd=self.work)
        self.assertGreaterEqual(forgotten["forgot"]["lessons"], 1)
        self.assertIsNone(self._pref_body("evolve-" + key4))
        conn = self.db()
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM projects").fetchone()["n"], 0)
        conn.close()

    def test_confirm_disputed_candidate_and_scope_change_flags(self) -> None:
        # contradiction on an unconfirmed candidate -> disputed; confirm requires --statement and adds confirmation
        lid = self._candidate("planning.dispute-candidate", category="planning",
                              reason="dispute-candidate", summary="Plan before edits", prefix="dc")
        out = self._fb(category="planning", reason="dispute-candidate", session="ses_dc_contra",
                       task_id="dc3", signal="negative", summary="Plan was ignored", lesson=lid,
                       effect="contradicts")
        self.assertTrue(out["disputed"])
        self.evolve("learn", "confirm", str(lid), expect=1)
        conf = self.evolve_json("learn", "confirm", str(lid), "--statement", "Plan before editing files")
        self.assertTrue(conf["ok"])
        self.assertEqual(conf["lesson"]["status"], "confirmed")
        self.assertEqual(conf["lesson"]["user_confirmations"], 1)
        self.assertEqual(conf["lesson"]["statement"], "Plan before editing files")
        self.assertEqual(self._pref_body("evolve-planning.dispute-candidate"), "Plan before editing files")
        # scope flags: project -> global and global -> project, with memo pref scope following
        conn = ev.connect()
        with ev.write_txn(conn):
            pid = int(ev.ensure_project(conn, str(self.work), time.time())["id"])
            l_to_global = self._seed_lesson(conn, pid, "scope.to-global", "Move to global", "candidate")
            l_to_project = self._seed_lesson(conn, None, "scope.to-project", "Move to project", "candidate",
                                             scope="global")
        conn.close()
        g = self.evolve_json("learn", "confirm", str(l_to_global), "--global")
        self.assertTrue(g["ok"])
        self.assertEqual(g["lesson"]["scope"], "global")
        self.assertIsNone(g["lesson"]["project_id"])
        self.assertEqual(self._pref_body("evolve-scope.to-global"), "Move to global")
        pr = self.evolve_json("learn", "confirm", str(l_to_project), "--project", cwd=self.work)
        self.assertTrue(pr["ok"])
        self.assertEqual(pr["lesson"]["scope"], "project")
        self.assertEqual(pr["lesson"]["project_id"], pid)
        self.assertEqual(self._pref_body("evolve-scope.to-project"), "Move to project")

    def test_lesson_key_scope_and_evidence_unique_constraints(self) -> None:
        conn = ev.connect()
        with ev.write_txn(conn):
            p1 = int(ev.ensure_project(conn, str(self.work), time.time())["id"])
            other = self.root / "uniqueness-b"; other.mkdir()
            p2 = int(ev.ensure_project(conn, str(other), time.time())["id"])
            l_global = self._seed_lesson(conn, None, "x.same-key", "Global", "candidate", scope="global")
            l_p1 = self._seed_lesson(conn, p1, "x.same-key", "P1", "candidate")
            l_p2 = self._seed_lesson(conn, p2, "x.same-key", "P2", "candidate")
            self.assertEqual(len({l_global, l_p1, l_p2}), 3)
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO lessons(key,scope,project_id,statement,status,first_seen_ts,last_seen_ts,"
                    "created_ts,updated_ts) VALUES('x.same-key','project',?, 'Dup','candidate',1,1,1,1)",
                    (p1,),
                )
            # rejected lesson frees the key/scope slot for a new candidate
            conn.execute("UPDATE lessons SET status='rejected', rejected_ts=1 WHERE id=?", (l_p1,))
            l_p1_new = self._seed_lesson(conn, p1, "x.same-key", "P1 new", "candidate")
            self.assertNotEqual(l_p1_new, l_p1)
            # lesson_evidence uniqueness with NULL-able feedback_id/event_id
            fid = 12345
            conn.execute(
                "INSERT INTO feedback(id,ts,session_id,project_id,source,category,signal,reason,created_ts)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (fid, 1.0, "ses_u", p1, "agent", "other", "negative", "r", 1.0),
            )
            eid1 = ev.insert_event(conn, "rewind.undo", {"action": "undo"}, session_id="ses_u", project_id=p1, ts=1.0)
            eid2 = ev.insert_event(conn, "rewind.undo", {"action": "restore"}, session_id="ses_u", project_id=p1, ts=2.0)
            conn.execute(
                "INSERT INTO lesson_evidence(lesson_id,kind,feedback_id,event_id,effect,task_id,session_id,"
                "project_id,added_ts) VALUES(?,?,?,?,?,?,?,?,?)",
                (l_p1_new, "feedback", fid, None, "supports", "t1", "ses_u", p1, 1.0),
            )
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO lesson_evidence(lesson_id,kind,feedback_id,event_id,effect,added_ts)"
                    " VALUES(?, 'feedback', ?, NULL, 'supports', 1.0)", (l_p1_new, fid)
                )
            # same feedback with a different effect is allowed (unique includes effect)
            conn.execute(
                "INSERT INTO lesson_evidence(lesson_id,kind,feedback_id,event_id,effect,added_ts)"
                " VALUES(?, 'feedback', ?, NULL, 'contradicts', 1.0)", (l_p1_new, fid)
            )
            # event evidence: feedback_id NULL; duplicate (event, effect) rejected, second event allowed
            conn.execute(
                "INSERT INTO lesson_evidence(lesson_id,kind,event_id,effect,task_id,session_id,project_id,added_ts)"
                " VALUES(?, 'event', ?, 'supports', 't2', 'ses_u', ?, 2.0)", (l_p1_new, eid1, p1)
            )
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO lesson_evidence(lesson_id,kind,event_id,effect,added_ts)"
                    " VALUES(?, 'event', ?, 'supports', 2.0)", (l_p1_new, eid1)
                )
            conn.execute(
                "INSERT INTO lesson_evidence(lesson_id,kind,event_id,effect,added_ts)"
                " VALUES(?, 'event', ?, 'supports', 3.0)", (l_p1_new, eid2)
            )
            # user_confirmation has nullable feedback/event ids but at most one per lesson
            conn.execute(
                "INSERT INTO lesson_evidence(lesson_id,kind,effect,added_ts)"
                " VALUES(?, 'user_confirmation', 'supports', 4.0)", (l_p1_new,)
            )
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO lesson_evidence(lesson_id,kind,effect,added_ts)"
                    " VALUES(?, 'user_confirmation', 'supports', 5.0)", (l_p1_new,)
                )
            ev._recount_lesson(conn, l_p1_new, 5.0)
            row = conn.execute("SELECT * FROM lessons WHERE id=?", (l_p1_new,)).fetchone()
            self.assertEqual((row["supporting_evidence"], row["contradicting_evidence"],
                              row["distinct_tasks"], row["distinct_sessions"],
                              row["distinct_projects"], row["user_confirmations"]), (3, 1, 3, 1, 1, 1))
        conn.close()

    def test_learning_off_and_report_friction_components(self) -> None:
        self._session("rep1"); self._session("rep2")
        self._fb(category="scope_selection", reason="minimal-change", session="rep1", task_id="R1",
                 summary="Keep changes small")
        self._fb(category="friction", reason="repeated_requirement", session="rep1", task_id="R1",
                 summary="Agent asked the same requirement again")
        self._fb(category="friction", reason="decision_reexplain", session="rep2", task_id="R2",
                 summary="User had to re-explain a decision")
        self.evolve("_ingest", input_text=json.dumps({
            "stream": "evidence", "type": "rewind.undo", "ts": time.time(), "session_id": "rep1",
            "source_event_id": "rep-rewind-1", "payload": {"action": "undo"}}) + "\n")
        rep = self.evolve_json("report", "--since", "7d", "--cwd", str(self.work))
        self.assertEqual(rep["counts"]["sessions"], 2)
        self.assertGreaterEqual(rep["counts"]["feedback"], 3)
        self.assertEqual(rep["counts"]["rewind_undo"], 1)
        self.assertEqual(rep["friction"]["sessions"], 2)
        self.assertEqual(rep["friction"]["average_score"], 20.0)
        self.assertEqual(rep["friction"]["median_score"], 20.0)
        comps = rep["friction"]["components"]
        self.assertEqual(comps["corrections"]["weight"], 10)
        self.assertEqual(comps["corrections"]["total_count"], 1)
        self.assertEqual(comps["corrections"]["rewind_undo_count"], 1)
        self.assertEqual(comps["corrections"]["average_score"], 9.0)
        self.assertEqual(comps["repeated_requirements"]["total_count"], 1)
        self.assertEqual(comps["repeated_requirements"]["average_score"], 6.0)
        self.assertEqual(comps["decision_reexplains"]["total_count"], 1)
        self.assertEqual(comps["decision_reexplains"]["average_score"], 5.0)
        by_session = {s["session_id"]: s for s in rep["friction"]["by_session"]}
        self.assertEqual(by_session["rep1"]["score"], 30)
        self.assertEqual(by_session["rep2"]["score"], 10)
        self.assertEqual(by_session["rep1"]["components"]["corrections"]["score"], 18)
        # since window filtering: old feedback excluded from default, included with all
        conn = ev.connect()
        with ev.write_txn(conn):
            proj = ev.find_project(conn, str(self.work))
            conn.execute(
                "INSERT INTO feedback(ts,session_id,project_id,source,category,signal,reason,summary,created_ts)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (time.time() - 10 * 86400, "ses_old", int(proj["id"]), "agent", "other",
                 "negative", "old-issue", "old feedback", time.time() - 10 * 86400),
            )
        conn.close()
        rep_all = self.evolve_json("report", "--since", "all", "--cwd", str(self.work))
        self.assertEqual(rep_all["counts"]["feedback"], rep["counts"]["feedback"] + 1)
        human = self.evolve("report", "--since", "7d", "--cwd", str(self.work))
        self.assertIn("Collaboration Friction Score", human.stdout)
        # an existing confirmed rule survives learning off while reflection stops creating new candidates
        keep_id = self._candidate("communication.keep-confirmed", category="communication",
                                  reason="keep-confirmed", summary="Keep answers concise", prefix="keep")
        self.assertTrue(self.evolve_json("learn", "confirm", str(keep_id))["ok"])
        self.assertEqual(self._pref_body("evolve-communication.keep-confirmed"), "Keep answers concise")
        self.evolve_json("learning", "off")
        self._fb(category="planning", reason="plan-first", session="rep1", task_id="P1")
        self._fb(category="planning", reason="plan-first", session="rep2", task_id="P2")
        off = self.evolve_json("reflect", "--session", "rep2", "--cwd", str(self.work), "--json")
        self.assertEqual(off["skipped"], "learning_disabled")
        self.assertEqual(off["created"], [])
        conn = self.db()
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM lessons WHERE key='planning.plan-first'").fetchone()["n"], 0)
        self.assertEqual(conn.execute("SELECT status FROM lessons WHERE id=?", (keep_id,)).fetchone()["status"],
                         "confirmed")
        conn.close()
        self.assertEqual(self._pref_body("evolve-communication.keep-confirmed"), "Keep answers concise")
        self.evolve_json("learning", "on")
        on = self.evolve_json("reflect", "--session", "rep2", "--cwd", str(self.work), "--json")
        self.assertEqual(len([c for c in on["created"] if c["key"] == "planning.plan-first"]), 1)

    def test_context_lessons_order_disputed_candidates_and_search(self) -> None:
        self.evolve_json("workstream", "create", "Lesson ctx", "--key", "lesson-ctx",
                         "--objective", "Context lessons", "--session", "ses_lctx")
        conn = ev.connect()
        with ev.write_txn(conn):
            pid = int(ev.find_project(conn, str(self.work))["id"])
            global_id = self._seed_lesson(conn, None, "scope_selection.same-rule", "Global rule text",
                                          "confirmed", scope="global")
            project_id = self._seed_lesson(conn, pid, "scope_selection.same-rule", "Project rule text",
                                           "confirmed")
            disputed_id = self._seed_lesson(conn, pid, "verification.strict-check",
                                            "Always run every check", "disputed")
            self._seed_lesson(conn, pid, "planning.plan-first", "Plan first", "candidate")
        conn.close()
        ctx = self.evolve_json("_context", "--session", "ses_lctx", "--mode", "first", "--query", "lesson-ctx")
        block = ctx["block"]
        self.assertIn("Confirmed lessons: ", block)
        self.assertLess(block.index("Project rule text"), block.index("Global rule text"))
        self.assertIn(f"Disputed lesson #{disputed_id} — review (evolve learn show {disputed_id})", block)
        self.assertIn("Pending lesson candidates: 1 (run: evolve learn candidates)", block)
        self.assertEqual([l["id"] for l in ctx["lessons"]["confirmed"]], [project_id, global_id])
        self.assertEqual(ctx["lessons"]["disputed"][0]["id"], disputed_id)
        self.assertEqual(ctx["lessons"]["candidate_count"], 1)
        # context query searches lessons too
        found = self.evolve_json("context", "--query", "strict check", "--cwd", str(self.work))
        self.assertIn("lesson", [r["type"] for r in found["results"]])
        # learning off hides pending candidate line but keeps existing confirmed/disputed rules
        self.evolve_json("learning", "off")
        ctx_off = self.evolve_json("_context", "--session", "ses_lctx_off", "--mode", "first",
                                   "--query", "lesson-ctx")
        self.assertNotIn("Pending lesson candidates:", ctx_off["block"])
        self.assertIn("Confirmed lessons:", ctx_off["block"])
        self.assertIn("Disputed lesson", ctx_off["block"])
        self.evolve_json("learning", "on")


class Phase4Tests(EvolveTestBase):
    def _add_minimal_change(self, *, extra: list[str] | None = None) -> dict:
        return self.evolve_json(
            "strategies", "add", "minimal-change", "--task-class", "bugfix-isolated",
            "--hint", "Locate related files, minimal change, targeted tests.",
            "--when", "isolated_bug", "--when", "stable_architecture",
            "--avoid", "systemic_design_problem", *(extra or []),
        )

    def _tag(self, session: str, task_class: str | None = "bugfix-isolated", **signals) -> dict:
        args = ["tag_task", "--session", session, "--task-class", task_class or "bugfix-isolated"]
        for k, v in signals.items():
            args += ["--signal", f"{k}={str(v).lower()}"]
        return self.evolve_json(*args)

    def test_strategy_add_show_conditional_selection_and_deterministic_arm(self) -> None:
        added = self._add_minimal_change()
        self.assertEqual(added["key"], "minimal-change")
        self.assertEqual(added["version"], 1)
        self.assertEqual(added["status"], "candidate")
        self.assertEqual(added["applicable_when"], ["isolated_bug", "stable_architecture"])
        self.assertEqual(added["avoid_when"], ["systemic_design_problem"])
        listed = self.evolve_json("strategies", "list", "--key", "minimal-change")
        self.assertEqual(len(listed), 1)
        shown = self.evolve_json("strategies", "show", "minimal-change")
        self.assertEqual(shown["latest"]["version"], 1)
        self.assertIsNone(shown["active"])
        self.assertIsNone(shown["experiment"])
        exp = self.evolve_json("strategies", "experiment", "start", "minimal-change",
                               "--ratio", "1.0", "--salt", "fixed-salt")
        self.assertEqual(exp["status"], "experiment")
        self.assertEqual(exp["config"]["experiment"]["ratio"], 1.0)
        self.assertEqual(exp["config"]["experiment"]["salt"], "fixed-salt")
        # Missing task_class -> no assignment / no hint.
        ctx0 = self.evolve_json("_context", "--session", "ses_p4_none", "--mode", "first",
                                "--query", "p4")
        self.assertEqual(ctx0["block"], "")
        self.assertEqual(ctx0["strategy"]["assignments"], [])
        # Wrong task class -> no participation even if signals match.
        self._tag("ses_p4_wrong", "feature-broad", isolated_bug=True, stable_architecture=True)
        ctx_wrong = self.evolve_json("_context", "--session", "ses_p4_wrong", "--mode", "first")
        self.assertNotIn("Strategy hint", ctx_wrong["block"])
        # Missing applicable_when signal -> no participation.
        self._tag("ses_p4_missing", isolated_bug=True)
        ctx_missing = self.evolve_json("_context", "--session", "ses_p4_missing", "--mode", "first")
        self.assertNotIn("Strategy hint", ctx_missing["block"])
        # avoid_when true blocks participation.
        self._tag("ses_p4_avoid", isolated_bug=True, stable_architecture=True,
                  systemic_design_problem=True)
        ctx_avoid = self.evolve_json("_context", "--session", "ses_p4_avoid", "--mode", "first")
        self.assertNotIn("Strategy hint", ctx_avoid["block"])
        conn = self.db()
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM evaluations").fetchone()["n"], 0)
        conn.close()
        # All conditions satisfied -> candidate arm -> hint line within 400 chars and evaluation row.
        self._tag("ses_p4_good", isolated_bug=True, stable_architecture=True)
        ctx = self.evolve_json("_context", "--session", "ses_p4_good", "--mode", "first")
        hint = ("Strategy hint (experiment): Locate related files, minimal change, targeted tests. "
                "Applies when isolated_bug, stable_architecture; avoid systemic_design_problem")
        self.assertIn(hint, ctx["block"])
        hint_line = next(line for line in ctx["block"].splitlines() if line.startswith("Strategy hint"))
        self.assertLessEqual(len(hint_line), 400)
        self.assertEqual(ctx["strategy"]["assignments"][0]["arm"], "candidate")
        self.assertTrue(ctx["strategy"]["assignments"][0]["experiment"])
        conn = self.db()
        erow = conn.execute("SELECT * FROM evaluations WHERE session_id='ses_p4_good'").fetchone()
        self.assertEqual(erow["arm"], "candidate")
        self.assertEqual(erow["task_class"], "bugfix-isolated")
        sig = json.loads(erow["signals_json"])
        self.assertTrue(sig["isolated_bug"] and sig["stable_architecture"])
        self.assertEqual(conn.execute(
            "SELECT COUNT(*) AS n FROM events WHERE type='strategy.assigned' AND session_id='ses_p4_good'"
        ).fetchone()["n"], 1)
        conn.close()
        # Same session is assigned exactly once and keeps the same arm.
        ctx_again = self.evolve_json("_context", "--session", "ses_p4_good", "--mode", "first")
        self.assertIn(hint, ctx_again["block"])
        self.assertEqual(len(ctx_again["strategy"]["assignments"]), 1)
        conn = self.db()
        self.assertEqual(conn.execute(
            "SELECT COUNT(*) AS n FROM evaluations WHERE session_id='ses_p4_good'").fetchone()["n"], 1)
        self.assertEqual(conn.execute(
            "SELECT COUNT(*) AS n FROM events WHERE type='strategy.assigned' AND session_id='ses_p4_good'"
        ).fetchone()["n"], 1)
        conn.close()
        # Deterministic arm formula with ratio 0.5.
        self.evolve_json("strategies", "experiment", "stop", "minimal-change")
        stopped = self.evolve_json("strategies", "experiment", "start", "minimal-change",
                                   "--ratio", "0.5", "--salt", "det-salt")
        self.assertEqual(stopped["status"], "experiment")
        for sid in ("ses_p4_det_a", "ses_p4_det_b"):
            self._tag(sid, isolated_bug=True, stable_architecture=True)
            expected = "candidate" if (int(hashlib.sha256(
                f"{sid}:minimal-change:det-salt".encode()).hexdigest(), 16) % 100) < 50 else "control"
            out = self.evolve_json("_context", "--session", sid, "--mode", "first")
            conn = self.db()
            row = conn.execute("SELECT arm FROM evaluations WHERE session_id=?", (sid,)).fetchone()
            conn.close()
            self.assertEqual(row["arm"], expected)
            if expected == "candidate":
                self.assertIn("Strategy hint (experiment):", out["block"])
            else:
                self.assertNotIn("Strategy hint", out["block"])
        # experiment stop returns candidate -> no further hints.
        stopped2 = self.evolve_json("strategies", "experiment", "stop", "minimal-change")
        self.assertEqual(stopped2["status"], "candidate")
        self._tag("ses_p4_after_stop", isolated_bug=True, stable_architecture=True)
        ctx_stop = self.evolve_json("_context", "--session", "ses_p4_after_stop", "--mode", "first")
        self.assertNotIn("Strategy hint", ctx_stop["block"])

    def test_promote_rollback_and_active_hint_lifecycle(self) -> None:
        self._add_minimal_change()
        self.evolve_json("strategies", "experiment", "start", "minimal-change",
                         "--ratio", "1.0", "--salt", "promote-salt")
        promoted = self.evolve_json("strategies", "promote", "minimal-change")
        self.assertEqual(promoted["strategy"]["status"], "active")
        self.assertIsNone(promoted["previous_active_version"])
        self._tag("ses_promoted", isolated_bug=True, stable_architecture=True)
        ctx = self.evolve_json("_context", "--session", "ses_promoted", "--mode", "first")
        self.assertIn("Strategy hint: Locate related files, minimal change, targeted tests.", ctx["block"])
        self.assertNotIn("Strategy hint (experiment):", ctx["block"])
        conn = self.db()
        erow = conn.execute("SELECT * FROM evaluations WHERE session_id='ses_promoted'").fetchone()
        self.assertEqual(erow["arm"], "none")
        self.assertEqual(conn.execute(
            "SELECT COUNT(*) AS n FROM events WHERE type='strategy.promoted'").fetchone()["n"], 1)
        conn.close()
        # Add v2, experiment, promote v2, then rollback restores v1.
        v2 = self.evolve_json("strategies", "add", "minimal-change", "--task-class", "bugfix-isolated",
                              "--hint", "V2 hint.", "--when", "isolated_bug")
        self.assertEqual(v2["version"], 2)
        self.evolve_json("strategies", "experiment", "start", "minimal-change",
                         "--ratio", "1.0", "--salt", "v2-salt")
        self._tag("ses_v2", isolated_bug=True, stable_architecture=True)
        ctx_v2 = self.evolve_json("_context", "--session", "ses_v2", "--mode", "first")
        self.assertIn("Strategy hint (experiment): V2 hint.", ctx_v2["block"])
        promoted2 = self.evolve_json("strategies", "promote", "minimal-change")
        self.assertEqual(promoted2["strategy"]["version"], 2)
        self.assertEqual(promoted2["strategy"]["status"], "active")
        self.assertEqual(promoted2["previous_active_version"], 1)
        shown = self.evolve_json("strategies", "show", "minimal-change")
        self.assertEqual(shown["active"]["version"], 2)
        self.assertEqual(next(v for v in shown["versions"] if v["version"] == 1)["status"], "retired")
        self._tag("ses_v2_active", isolated_bug=True, stable_architecture=True)
        ctx_active2 = self.evolve_json("_context", "--session", "ses_v2_active", "--mode", "first")
        self.assertIn("Strategy hint: V2 hint.", ctx_active2["block"])
        self.assertNotIn("Strategy hint (experiment):", ctx_active2["block"])
        rolled = self.evolve_json("strategies", "rollback", "minimal-change")
        self.assertEqual(rolled["action"], "promote_rolled_back")
        self.assertEqual(rolled["from_version"], 2)
        self.assertEqual(rolled["to_version"], 1)
        self.assertEqual(rolled["active"]["version"], 1)
        self._tag("ses_v1_restored", isolated_bug=True, stable_architecture=True)
        ctx_v1 = self.evolve_json("_context", "--session", "ses_v1_restored", "--mode", "first")
        self.assertIn("Strategy hint: Locate related files, minimal change, targeted tests.", ctx_v1["block"])
        # Rolling back again removes the last active hint (no previous active version).
        rolled2 = self.evolve_json("strategies", "rollback", "minimal-change")
        self.assertEqual(rolled2["action"], "promote_rolled_back")
        self.assertIsNone(rolled2["to_version"])
        self.assertIsNone(rolled2["active"])
        self._tag("ses_no_hint", isolated_bug=True, stable_architecture=True)
        ctx_none = self.evolve_json("_context", "--session", "ses_no_hint", "--mode", "first")
        self.assertNotIn("Strategy hint", ctx_none["block"])
        # experiment stop path leaves candidate (no active hint)
        self.evolve_json("strategies", "add", "minimal-change", "--task-class", "bugfix-isolated",
                         "--hint", "V3 hint.", "--when", "isolated_bug")
        self.evolve_json("strategies", "experiment", "start", "minimal-change",
                         "--ratio", "1.0", "--salt", "v3-salt")
        stop = self.evolve_json("strategies", "experiment", "stop", "minimal-change")
        self.assertEqual(stop["status"], "candidate")
        conn = self.db()
        self.assertEqual(conn.execute(
            "SELECT COUNT(*) AS n FROM events WHERE type='strategy.promoted'").fetchone()["n"], 2)
        self.assertGreaterEqual(conn.execute(
            "SELECT COUNT(*) AS n FROM events WHERE type='strategy.rolled_back'").fetchone()["n"], 3)
        conn.close()

    def test_evaluation_metrics_report_and_evaluate(self) -> None:
        self._add_minimal_change()
        self.evolve_json("strategies", "experiment", "start", "minimal-change",
                         "--ratio", "0.5", "--salt", "report-salt-1")
        selected: dict[str, str] = {}
        for i in range(200):
            sid = f"ses_ab_{i}"
            arm = "candidate" if (int(hashlib.sha256(
                f"{sid}:minimal-change:report-salt-1".encode()).hexdigest(), 16) % 100) < 50 else "control"
            if arm not in selected:
                selected[arm] = sid
            if len(selected) == 2:
                break
        cand_sid, ctrl_sid = selected["candidate"], selected["control"]
        self._tag(cand_sid, isolated_bug=True, stable_architecture=True)
        self._tag(ctrl_sid, isolated_bug=True, stable_architecture=True)
        ctx_c = self.evolve_json("_context", "--session", cand_sid, "--mode", "first")
        ctx_k = self.evolve_json("_context", "--session", ctrl_sid, "--mode", "first")
        self.assertIn("Strategy hint (experiment):", ctx_c["block"])
        self.assertNotIn("Strategy hint", ctx_k["block"])
        conn = self.db()
        ec = conn.execute("SELECT * FROM evaluations WHERE session_id=?", (cand_sid,)).fetchone()
        ek = conn.execute("SELECT * FROM evaluations WHERE session_id=?", (ctrl_sid,)).fetchone()
        self.assertEqual(ec["arm"], "candidate")
        self.assertEqual(ek["arm"], "control")
        conn.close()
        # Events drive metrics updated on snapshot: negative feedback + rewind.undo on candidate session.
        self.evolve_json("feedback", "add", "--category", "scope_selection", "--signal", "negative",
                         "--reason", "minimal-change", "--summary", "Too broad",
                         "--session", cand_sid, "--task-id", "F1")
        self.evolve("_ingest", input_text=json.dumps({
            "stream": "evidence", "type": "rewind.undo", "ts": time.time(), "session_id": cand_sid,
            "source_event_id": "p4-rewind-1", "payload": {"action": "undo"}}) + "\n")
        self.evolve_json("snapshot", "--session", cand_sid, "--cwd", str(self.work))
        conn = self.db()
        metrics = json.loads(conn.execute(
            "SELECT metrics_json FROM evaluations WHERE session_id=?", (cand_sid,)).fetchone()[0])
        for key in ("user_corrections", "rewind_undo_count", "tool_errors", "files_changed",
                    "checkpoints", "duration_seconds", "context_chars", "friction_score",
                    "friction_components"):
            self.assertIn(key, metrics)
        self.assertEqual(metrics["user_corrections"], 1)
        self.assertEqual(metrics["rewind_undo_count"], 1)
        self.assertGreaterEqual(metrics["friction_score"], 18)
        self.assertGreater(metrics["context_chars"], 0)
        conn.close()
        success = self.evolve_json("evaluate", cand_sid, "--success", "--note", "Fixed bug cleanly")
        self.assertEqual(success["outcome"], "success")
        self.assertEqual(success["updated"], 1)
        self.assertEqual(success["evaluations"][0]["metrics"]["explicit_outcome"], "success")
        failure = self.evolve_json("evaluate", ctrl_sid, "--failure")
        self.assertEqual(failure["outcome"], "failure")
        conn = self.db()
        self.assertEqual(conn.execute(
            "SELECT verified_outcomes FROM strategies WHERE key='minimal-change'").fetchone()[0], 1)
        conn.close()
        rep = self.evolve_json("strategies", "report", "--min-sample", "1")
        self.assertEqual(rep["min_sample"], 1)
        self.assertEqual(rep["summary"]["strategies"], 1)
        s = rep["strategies"][0]
        self.assertEqual(s["key"], "minimal-change")
        self.assertFalse(s["small_sample"])
        self.assertEqual(s["arms"]["candidate"]["n"], 1)
        self.assertEqual(s["arms"]["candidate"]["outcomes"]["success"], 1)
        self.assertEqual(s["arms"]["candidate"]["success_rate"], 1.0)
        self.assertEqual(s["arms"]["candidate"]["metrics"]["friction_score"]["avg"],
                         float(metrics["friction_score"]))
        self.assertEqual(s["arms"]["control"]["n"], 1)
        self.assertEqual(s["arms"]["control"]["outcomes"]["failure"], 1)
        self.assertEqual(s["arms"]["control"]["success_rate"], 0.0)
        self.assertTrue(s["by_context"])
        self.assertEqual(s["by_context"][0]["task_class"], "bugfix-isolated")
        self.assertIn("candidate", s["by_context"][0]["arms"])
        self.assertIn("control", s["by_context"][0]["arms"])
        self.assertFalse(s["by_context"][0]["small_sample"])
        rep_default = self.evolve_json("strategies", "report")
        self.assertTrue(rep_default["strategies"][0]["small_sample"])
        self.assertTrue(rep_default["strategies"][0]["by_context"][0]["small_sample"])
        rep_key = self.evolve_json("strategies", "report", "--key", "other-key")
        self.assertEqual(rep_key["strategies"], [])
        human = self.evolve("strategies", "report", "--min-sample", "1")
        self.assertIn("Strategy report", human.stdout)
        self.assertIn("minimal-change v1", human.stdout)
        self.assertIn("candidate: n=1", human.stdout)
        self.assertIn("control: n=1", human.stdout)
        # evaluate a session without any strategy records arm=none row and updates in place
        self.evolve_json("session", "update", "--session", "ses_eval_none", "--objective", "No strategy")
        ev1 = self.evolve_json("evaluate", "ses_eval_none", "--success")
        self.assertEqual(ev1["evaluations"][0]["arm"], "none")
        self.assertIsNone(ev1["evaluations"][0]["strategy_id"])
        ev2 = self.evolve_json("evaluate", "ses_eval_none", "--failure", "--note", "Changed to failure")
        self.assertEqual(ev2["evaluations"][0]["outcome"], "failure")
        conn = self.db()
        self.assertEqual(conn.execute(
            "SELECT COUNT(*) AS n FROM evaluations WHERE session_id='ses_eval_none'").fetchone()["n"], 1)
        conn.close()

    def test_tag_task_auto_signal_forget_export_import(self) -> None:
        self.evolve_json("workstream", "create", "Auto WS", "--key", "auto-ws",
                         "--objective", "Auto signals", "--session", "ses_auto_1")
        for i in (1, 2):
            self.evolve("_ingest", input_text=json.dumps({
                "stream": "evidence", "type": "rewind.undo", "ts": time.time(),
                "session_id": "ses_auto_1", "source_event_id": f"auto-rw-{i}",
                "payload": {"action": "undo"}}) + "\n")
        tagged = self.evolve_json("tag_task", "--session", "ses_auto_1", "--task-class", "bugfix-isolated",
                                  "--signals-json", json.dumps({"isolated_bug": True}))
        self.assertTrue(tagged["auto_signals"]["repeated_patch_failures"])
        self.assertTrue(tagged["signals"]["repeated_patch_failures"])
        self.assertTrue(tagged["signals"]["isolated_bug"])
        conn = self.db()
        stored = json.loads(conn.execute(
            "SELECT task_signals_json FROM sessions WHERE id='ses_auto_1'").fetchone()[0])
        self.assertTrue(stored["repeated_patch_failures"])
        conn.close()
        self.evolve("tag_task", "--session", "ses_auto_bad", "--task-class", "Bad Class!", expect=1)
        # export/import includes strategies and evaluations
        self._add_minimal_change()
        self.evolve_json("strategies", "experiment", "start", "minimal-change",
                         "--ratio", "1.0", "--salt", "export-salt")
        self._tag("ses_p4_exp", isolated_bug=True, stable_architecture=True)
        self.evolve_json("_context", "--session", "ses_p4_exp", "--mode", "first")
        self.evolve_json("evaluate", "ses_p4_exp", "--success")
        export_file = self.root / "phase4-export.jsonl"
        export_file.write_text(self.evolve("export").stdout, encoding="utf-8")
        fresh = self.root / "fresh-phase4"
        fresh.mkdir()
        imp = self.evolve("import", str(export_file), "--json", env_extra={"EVOLVE_HOME": str(fresh)})
        imp_data = json.loads(imp.stdout)
        self.assertGreaterEqual(imp_data["imported"]["strategies"], 1)
        self.assertGreaterEqual(imp_data["imported"]["evaluations"], 1)
        strat = self.evolve_json("strategies", "list", env_extra={"EVOLVE_HOME": str(fresh)})
        self.assertEqual(strat[0]["key"], "minimal-change")
        # forget --session removes its evaluation, but root strategy remains
        forgotten = self.evolve_json("forget", "--session", "ses_p4_exp")
        self.assertGreaterEqual(forgotten["forgot"]["evaluations"], 1)
        conn = self.db()
        self.assertEqual(conn.execute(
            "SELECT COUNT(*) AS n FROM evaluations WHERE session_id='ses_p4_exp'").fetchone()["n"], 0)
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM strategies").fetchone()["n"], 1)
        conn.close()
        # forget --all wipes strategies and evaluations too
        self.evolve_json("forget", "--all")
        conn = self.db()
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM strategies").fetchone()["n"], 0)
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM evaluations").fetchone()["n"], 0)
        conn.close()


class Phase5Tests(EvolveTestBase):
    def test_experience_add_list_show_verify_and_never_auto_injected(self) -> None:
        secret = "sk-ABCDEFGHIJKLMNOPQRSTUVWXYZ123456"
        e = self.evolve_json(
            "experience", "add", "Remember /home/example/projektid/foo uses config before edits",
            "--kind", "gotcha", "--scope", "project",
            "--environment", json.dumps({"os": "CachyOS", "api_key": secret, "note": "plain"}),
            "--source", "user", "--verification", json.dumps({"method": "manual", "checked": True}),
        )
        self.assertEqual(e["trust"], "local_verified")
        self.assertEqual(e["kind"], "gotcha")
        self.assertEqual(e["scope"], "project")
        self.assertEqual(e["source"], "user")
        self.assertTrue(e["verification"]["checked"])
        self.assertEqual(e["environment"]["os"], "CachyOS")
        self.assertNotIn(secret, json.dumps(e["environment"]))
        self.assertIn("[redacted]", json.dumps(e["environment"]))
        e2 = self.evolve_json("experience", "add", "--statement", f"Inspect {secret} carefully",
                              "--kind", "pattern", "--trust", "untrusted", "--source", "test")
        self.assertEqual(e2["trust"], "untrusted")
        self.assertNotIn(secret, e2["statement"])
        self.assertIn("[redacted]", e2["statement"])
        # validation
        self.evolve("experience", "add", "--kind", "gotcha", expect=1)
        self.evolve("experience", "add", "x", "--environment", "{bad", expect=1)
        self.evolve("experience", "add", "x", "--kind", "Bad Kind!", expect=1)
        self.evolve("experience", "show", "9999", expect=1)
        listed = self.evolve_json("experience", "list")
        self.assertEqual({x["id"] for x in listed}, {e["id"], e2["id"]})
        self.assertEqual([x["id"] for x in self.evolve_json("experience", "list", "--trust", "untrusted")],
                         [e2["id"]])
        self.assertEqual([x["id"] for x in self.evolve_json("experience", "list", "--kind", "gotcha")],
                         [e["id"]])
        shown = self.evolve_json("experience", "show", str(e["id"]))
        self.assertEqual(shown["statement"], e["statement"])
        verified = self.evolve_json("experience", "verify", str(e2["id"]), "--note", "locally reviewed")
        self.assertEqual(verified["trust"], "local_verified")
        self.assertEqual(verified["verification"]["verified_by"], "user_cli")
        self.assertEqual(verified["verification"]["verification_note"], "locally reviewed")
        self.assertIsNotNone(verified["verification"]["verified_ts"])
        self.assertEqual(self.evolve_json("experience", "list", "--trust", "untrusted"), [])
        # experiences never become lessons/rules/memo prefs/events automatically
        self.evolve_json("workstream", "create", "Exp Ctx", "--key", "exp-ctx",
                         "--objective", "Other context", "--session", "ses_exp_ctx")
        ctx = self.evolve_json("_context", "--session", "ses_exp_ctx", "--mode", "first", "--query", "exp-ctx")
        self.assertIn("Workstream: exp-ctx", ctx["block"])
        self.assertNotIn("Remember /home/example", ctx["block"])
        self.assertNotIn("Inspect", ctx["block"])
        conn = self.db()
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM lessons").fetchone()["n"], 0)
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM sync_operations").fetchone()["n"], 0)
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM events").fetchone()["n"], 0)
        conn.close()
        prefs = json.loads(self.memo("pref", "list", "--json", "--cwd", str(self.work)).stdout)["preferences"]
        self.assertEqual(prefs, [])
        prof = self.evolve_json("profile", cwd=self.work)
        self.assertEqual(prof["experiences"], {"total": 2, "local_verified": 2, "untrusted": 0})
        human = self.evolve("profile", cwd=self.work)
        self.assertIn("Experiences: total=2", human.stdout)
        self.evolve_json("forget", "--all")
        conn = self.db()
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM experiences").fetchone()["n"], 0)
        conn.close()

    def test_export_import_experiences_untrusted_paths_secrets_dedupe_and_no_rules(self) -> None:
        secret = "sk-ABCDEFGHIJKLMNOPQRSTUVWXYZ654321"
        local = self.evolve_json(
            "experience", "add", "Check /home/example/projektid/secret/file.py before ship",
            "--kind", "gotcha",
            "--environment", json.dumps({
                "os": "Linux", "path": "/home/example/projektid/secret",
                "nested": {"cwd": "/tmp/private", "files": ["/etc/passwd"], "ok": True},
                "token": secret,
            }),
            "--source", "user",
        )
        bundle = json.loads(self.evolve("export", "--experiences").stdout)
        self.assertEqual(bundle["schema"], "evolve.experiences.v1")
        self.assertEqual(bundle["count"], 1)
        item = bundle["experiences"][0]
        self.assertIn("[path]", item["statement"])
        for forbidden in ("/home/example", "/tmp/", "/etc/", secret):
            self.assertNotIn(forbidden, json.dumps(item, ensure_ascii=False))
        self.assertNotIn("path", item["environment"])
        self.assertNotIn("cwd", item["environment"]["nested"])
        self.assertNotIn("files", item["environment"]["nested"])
        self.assertTrue(item["environment"]["nested"]["ok"])
        # Crafted bundle: claims local_verified, has paths/secrets, plus one invalid item.
        malicious = {
            "schema": "evolve.experiences.v1",
            "experiences": [
                {
                    "kind": "gotcha",
                    "statement": f"Remote /home/example/secret/file.py uses {secret}",
                    "scope": "global", "trust": "local_verified", "created_ts": 1,
                    "environment": {
                        "cwd": "/home/example/x", "os": "Linux", "token": secret,
                        "nested": {"file": "/etc/passwd", "keep": 1},
                    },
                    "verification": {
                        "trust": "local_verified", "note": "/home/example/verify", "token": secret,
                    },
                    "source": "remote /home/example/x",
                },
                {"kind": "Bad Kind!", "statement": "should be skipped"},
                {
                    "statement": "Valid imported /tmp/x/foo experience",
                    "trust": "untrusted", "source": "peer",
                    "environment": {"nested": {"path": "/var/secret", "ok": "yes"}},
                    "verification": {"ok": True},
                },
            ],
        }
        bundle_file = self.root / "phase5-bundle.json"
        bundle_file.write_text(json.dumps(malicious), encoding="utf-8")
        fresh = self.root / "fresh-phase5"
        fresh.mkdir()
        env_extra = {"EVOLVE_HOME": str(fresh)}
        imp = self.evolve_json("import-experiences", str(bundle_file), env_extra=env_extra)
        self.assertEqual(imp["imported"], 2)
        self.assertEqual(imp["skipped"], 1)
        self.assertEqual(imp["trust"], "untrusted")
        conn = sqlite3.connect(str(fresh / "evolve.db"))
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM experiences ORDER BY id").fetchall()
        self.assertEqual(len(rows), 2)
        for r in rows:
            self.assertEqual(r["trust"], "untrusted")
            self.assertEqual(r["source"], "import")
            joined = r["statement"] + r["environment_json"] + r["verification_json"]
            for forbidden in ("/home/example", "/tmp/", "/etc/", "/var/", secret):
                self.assertNotIn(forbidden, joined)
            self.assertIn("[path]", r["statement"])
            ver = json.loads(r["verification_json"])
            self.assertTrue(ver["imported"])
            self.assertIn("import_hash", ver)
        ver0 = json.loads(rows[0]["verification_json"])
        self.assertEqual(ver0["original_trust"], "local_verified")
        self.assertNotIn("/home/example", ver0.get("original_source", ""))
        env0 = json.loads(rows[0]["environment_json"])
        self.assertNotIn("cwd", env0)
        self.assertNotIn("file", env0["nested"])
        self.assertEqual(env0["nested"]["keep"], 1)
        self.assertEqual(env0["os"], "Linux")
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM lessons").fetchone()["n"], 0)
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM sync_operations").fetchone()["n"], 0)
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM feedback").fetchone()["n"], 0)
        imported_id = int(rows[0]["id"])
        conn.close()
        # Imported experiences are never auto-injected or auto-confirmed.
        self.evolve_json("workstream", "create", "Imp Ctx", "--key", "imp-ctx",
                         "--objective", "Imported context", "--session", "ses_imp", env_extra=env_extra)
        ctx = self.evolve_json("_context", "--session", "ses_imp", "--mode", "first",
                               "--query", "imp-ctx", env_extra=env_extra)
        self.assertEqual(ctx["lessons"], {"confirmed": [], "disputed": [], "candidate_count": 0})
        self.assertNotIn("Remote", ctx["block"])
        self.assertNotIn("Valid imported", ctx["block"])
        self.assertEqual(self.evolve_json("learn", "candidates", env_extra=env_extra), [])
        refl = self.evolve_json("reflect", "--session", "ses_imp", "--cwd", str(self.work), env_extra=env_extra)
        self.assertEqual(refl["created"], [])
        # Idempotent re-import via import hash.
        imp2 = self.evolve_json("import-experiences", str(bundle_file), env_extra=env_extra)
        self.assertEqual(imp2["imported"], 0)
        self.assertEqual(imp2["ids"], [])
        self.assertEqual(imp2["skipped"], 3)
        conn = sqlite3.connect(str(fresh / "evolve.db"))
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM experiences").fetchone()[0], 2)
        conn.close()
        # Explicit local CLI verification marks it verified, but still creates no rule/pref/context hint.
        verified = self.evolve_json("experience", "verify", str(imported_id), "--note", "locally reviewed",
                                    env_extra=env_extra)
        self.assertEqual(verified["trust"], "local_verified")
        conn = sqlite3.connect(str(fresh / "evolve.db"))
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM lessons").fetchone()[0], 0)
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM sync_operations").fetchone()[0], 0)
        conn.close()
        prefs = json.loads(self.memo("pref", "list", "--json", "--cwd", str(self.work)).stdout)["preferences"]
        self.assertEqual(prefs, [])
        ctx2 = self.evolve_json("_context", "--session", "ses_imp2", "--mode", "first",
                                "--query", "imp-ctx", env_extra=env_extra)
        self.assertNotIn("Remote", ctx2["block"])
        self.assertNotIn("Valid imported", ctx2["block"])
        prof = self.evolve_json("profile", cwd=self.work, env_extra=env_extra)
        self.assertEqual(prof["experiences"], {"total": 2, "local_verified": 1, "untrusted": 1})
        bad_file = self.root / "bad-exp.json"
        bad_file.write_text("{not json", encoding="utf-8")
        self.evolve("import-experiences", str(bad_file), expect=1, env_extra=env_extra)
        # Regular full backup export/import includes experiences too.
        full_file = self.root / "phase5-full.jsonl"
        full_file.write_text(self.evolve("export").stdout, encoding="utf-8")
        fresh2 = self.root / "fresh-phase5-full"
        fresh2.mkdir()
        imp_full = self.evolve("import", str(full_file), "--json", env_extra={"EVOLVE_HOME": str(fresh2)})
        self.assertGreaterEqual(json.loads(imp_full.stdout)["imported"]["experiences"], 1)
        listed2 = self.evolve_json("experience", "list", env_extra={"EVOLVE_HOME": str(fresh2)})
        self.assertEqual(len(listed2), 1)
        self.assertEqual(listed2[0]["id"], local["id"])


if __name__ == "__main__":
    unittest.main()
