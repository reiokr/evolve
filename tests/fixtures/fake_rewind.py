#!/usr/bin/env python3
"""Minimal fake rewind CLI for Evolve's self-contained unit tests.

Implements only the checkpoint commands Evolve uses:
  rewind save PATH... [-m NOTE] [--session ID] [--json]
  rewind list [--path PATH] [--match TEXT] [--session ID] [--limit N] [--json]

State is a JSON file under REWIND_HOME (or ~/.local/share/rewind); the real
user store is never touched. This is a test fixture, not a rewind replacement.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
import time
from pathlib import Path
from typing import Any


def store_dir() -> Path:
    return Path(os.environ.get("REWIND_HOME") or (Path.home() / ".local/share/rewind")).expanduser()


def state_path() -> Path:
    return store_dir() / "fake_rewind_checkpoints.json"


def _load() -> list[dict[str, Any]]:
    try:
        data = json.loads(state_path().read_text(encoding="utf-8"))
    except Exception:
        return []
    return data if isinstance(data, list) else []


def _save(items: list[dict[str, Any]]) -> None:
    root = store_dir()
    root.mkdir(parents=True, exist_ok=True)
    tmp = root / f".fake_rewind.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, state_path())


def _norm(path: str, cwd: str | None = None) -> str:
    base = os.path.realpath(os.path.abspath(cwd or os.getcwd()))
    p = path if os.path.isabs(path) else os.path.join(base, path)
    return os.path.realpath(os.path.abspath(p))


def _fmt_time(ts: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))


def _path_touches(saved: str, target: str) -> bool:
    if saved == target:
        return True
    prefix = target.rstrip(os.sep) + os.sep
    return saved.startswith(prefix)


def _print_json(obj: Any) -> None:
    print(json.dumps(obj, ensure_ascii=False))


def cmd_save(args: argparse.Namespace) -> int:
    cwd = os.getcwd()
    paths = [_norm(p, cwd) for p in args.paths]
    missing = [p for p in paths if not os.path.lexists(p)]
    if missing:
        print(f"rewind: path not found: {missing[0]}", file=sys.stderr)
        return 1
    root = store_dir()
    root.mkdir(parents=True, exist_ok=True)
    with open(root / ".fake_rewind.lock", "w", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        items = _load()
        ts = time.time()
        cp_id = max((int(cp.get("id") or 0) for cp in items), default=0) + 1
        item = {
            "id": cp_id,
            "ts": ts,
            "time": _fmt_time(ts),
            "kind": "edit",
            "source": "cli",
            "tool": "save",
            "reason": "",
            "internal": False,
            "session_id": args.session,
            "call_id": None,
            "cwd": cwd,
            "note": args.note,
            "path_count": len(paths),
            "paths": paths[:10],
        }
        items.append(item)
        _save(items)
    if args.json:
        _print_json({"created": True, "id": cp_id})
    elif not args.quiet:
        print(f"saved checkpoint #{cp_id}")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    cwd = os.getcwd()
    items = _load()
    if args.session:
        items = [cp for cp in items if cp.get("session_id") == args.session]
    if args.path:
        target = _norm(args.path, cwd)
        items = [
            cp for cp in items
            if any(_path_touches(str(p), target) for p in cp.get("paths") or [])
        ]
    if args.match:
        needle = str(args.match)
        items = [
            cp for cp in items
            if any(needle in str(p) for p in cp.get("paths") or [])
        ]
    items.sort(key=lambda cp: (float(cp.get("ts") or 0), int(cp.get("id") or 0)), reverse=True)
    limit = max(0, int(args.limit))
    items = items[:limit]
    if args.json:
        _print_json(items)
        return 0
    if not items:
        print("no checkpoints")
        return 0
    for cp in items:
        print(f"#{cp['id']}  {cp.get('time', '')}  {cp.get('path_count', 0)} file(s)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="rewind")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("save")
    sp.add_argument("paths", nargs="+")
    sp.add_argument("-m", "--note")
    sp.add_argument("--session")
    sp.add_argument("--source", default="cli")
    sp.add_argument("--tool")
    sp.add_argument("--call")
    sp.add_argument("--reason")
    sp.add_argument("--max-bytes", type=int)
    sp.add_argument("--json", action="store_true")
    sp.add_argument("--quiet", "-q", action="store_true")
    sp.set_defaults(func=cmd_save)

    lp = sub.add_parser("list")
    lp.add_argument("--path", "-p")
    lp.add_argument("--match", "-m")
    lp.add_argument("--limit", "-n", type=int, default=20)
    lp.add_argument("--all", "-a", action="store_true")
    lp.add_argument("--session")
    lp.add_argument("--json", action="store_true")
    lp.set_defaults(func=cmd_list)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
