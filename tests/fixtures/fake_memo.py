#!/usr/bin/env python3
"""Minimal fake memo CLI for Evolve's self-contained unit tests.

Implements only the preference commands Evolve uses:
  memo pref set KEY TEXT [--project] [--cwd DIR] [--session ID] [--json]
  memo pref list [--scope all|global|project] [--cwd DIR] [--json]
  memo pref remove KEY [--scope all|global|project] [--cwd DIR] [--json]

State is a JSON file under MEMO_HOME (or ~/.local/share/memo); the real user
store is never touched. This is a test fixture, not a memo replacement.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


def store_dir() -> Path:
    return Path(os.environ.get("MEMO_HOME") or (Path.home() / ".local/share/memo")).expanduser()


def state_path() -> Path:
    return store_dir() / "fake_memo_state.json"


def now_ts() -> float:
    return time.time()


def resolve_project_root(cwd: str | None) -> str:
    cwd_abs = os.path.realpath(os.path.abspath(cwd or os.getcwd()))
    try:
        cp = subprocess.run(
            ["git", "-C", cwd_abs, "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, timeout=1.5,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"},
        )
        if cp.returncode == 0 and cp.stdout.strip():
            return os.path.realpath(cp.stdout.strip())
    except Exception:
        pass
    return cwd_abs


def _load() -> list[dict[str, Any]]:
    try:
        data = json.loads(state_path().read_text(encoding="utf-8"))
    except Exception:
        return []
    return data if isinstance(data, list) else []


def _save(prefs: list[dict[str, Any]]) -> None:
    root = store_dir()
    root.mkdir(parents=True, exist_ok=True)
    tmp = root / f".fake_memo_state.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(prefs, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, state_path())


def _mutate(fn):
    root = store_dir()
    root.mkdir(parents=True, exist_ok=True)
    with open(root / ".fake_memo.lock", "w", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        prefs = _load()
        result = fn(prefs)
        _save(prefs)
        return result


def _matches_scope(pref: dict[str, Any], scope: str, root: str) -> bool:
    if scope == "global":
        return pref.get("scope") == "global"
    if scope == "project":
        return pref.get("scope") == "project" and (
            os.path.realpath(str(pref.get("project_root") or "")) == os.path.realpath(root)
        )
    return True


def _public_prefs(scope: str, cwd: str | None) -> list[dict[str, Any]]:
    root = resolve_project_root(cwd)
    return [
        p for p in _load()
        if not p.get("archived") and _matches_scope(p, scope, root)
    ]


def _print_json(obj: Any) -> None:
    print(json.dumps(obj, ensure_ascii=False))


def cmd_pref(args: argparse.Namespace) -> int:
    sub = args.pref_cmd
    cwd_abs = os.path.realpath(os.path.abspath(getattr(args, "cwd", None) or os.getcwd()))
    root = resolve_project_root(cwd_abs)
    if sub == "list":
        prefs = _public_prefs(args.scope, cwd_abs)
        if args.json:
            _print_json({"preferences": prefs})
        elif not prefs:
            print("no preferences")
        else:
            for p in prefs:
                print(f"{p['key']}  [{p['scope']}]  {p.get('body', '')}")
        return 0

    if sub == "set":
        scope = "project" if args.to_project else "global"
        project_root = root if scope == "project" else None
        text = str(args.text)

        def apply(prefs: list[dict[str, Any]]) -> dict[str, Any]:
            ts = now_ts()
            existing = None
            for p in prefs:
                if p.get("archived") or p.get("key") != args.key or p.get("scope") != scope:
                    continue
                if scope == "project" and (
                    os.path.realpath(str(p.get("project_root") or "")) != root
                ):
                    continue
                existing = p
                break
            if existing is not None:
                changed = existing.get("body") != text
                existing["body"] = text
                existing["title"] = text[:100]
                existing["updated_ts"] = ts
                existing["cwd"] = cwd_abs
                if args.session:
                    existing["source_session"] = args.session
                return {"created": False, "updated": changed, "memory": existing}
            next_id = max((int(p.get("id") or 0) for p in prefs), default=0) + 1
            memory = {
                "id": next_id,
                "created_ts": ts,
                "updated_ts": ts,
                "scope": scope,
                "project_root": project_root,
                "kind": "preference",
                "key": args.key,
                "title": text[:100],
                "body": text,
                "tags": [],
                "pinned": True,
                "source_session": args.session,
                "cwd": cwd_abs,
                "archived": False,
            }
            prefs.append(memory)
            return {"created": True, "updated": False, "memory": memory}

        result = _mutate(apply)
        if args.json:
            _print_json(result)
        else:
            verb = "saved" if result["created"] else ("updated" if result["updated"] else "unchanged")
            print(f"{verb} preference [{scope}] key={args.key}")
        return 0

    if sub == "remove":
        removed: list[int] = []

        def apply(prefs: list[dict[str, Any]]) -> None:
            ts = now_ts()
            for p in prefs:
                if p.get("archived") or p.get("key") != args.key:
                    continue
                if not _matches_scope(p, args.scope, root):
                    continue
                p["archived"] = True
                p["updated_ts"] = ts
                removed.append(int(p.get("id") or 0))

        _mutate(apply)
        if not removed:
            print(f"memo: no active preference with key {args.key!r}", file=sys.stderr)
            return 1
        if args.json:
            _print_json({"removed": removed, "key": args.key})
        else:
            print(f"removed preference key={args.key}")
        return 0

    raise SystemExit(f"unknown pref subcommand {sub!r}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="memo")
    sub = parser.add_subparsers(dest="cmd", required=True)
    pref = sub.add_parser("pref")
    psub = pref.add_subparsers(dest="pref_cmd", required=True)

    ps = psub.add_parser("set")
    ps.add_argument("key")
    ps.add_argument("text")
    ps.add_argument("--project", dest="to_project", action="store_true")
    ps.add_argument("--session")
    ps.add_argument("--cwd")
    ps.add_argument("--force", action="store_true")
    ps.add_argument("--json", action="store_true")

    pl = psub.add_parser("list")
    pl.add_argument("--scope", choices=("all", "global", "project"), default="all")
    pl.add_argument("--cwd")
    pl.add_argument("--json", action="store_true")

    pr = psub.add_parser("remove")
    pr.add_argument("key")
    pr.add_argument("--scope", choices=("all", "global", "project"), default="all")
    pr.add_argument("--cwd")
    pr.add_argument("--json", action="store_true")
    pref.set_defaults(func=cmd_pref)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
