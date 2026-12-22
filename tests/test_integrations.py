#!/usr/bin/env python3
"""Optional integration tests against real memo/rewind CLIs.

Unit tests (test_evolve.py, test_web.py) use self-contained fixture CLIs and
always run. These tests exercise the real `memo`/`rewind` executables when they
are installed; otherwise they are skipped, so a fresh checkout or CI stays
green without sibling checkouts.

Find the tools via EVOLVE_REAL_MEMO_BIN / EVOLVE_REAL_REWIND_BIN, PATH, or
~/.local/bin. Every test still overrides MEMO_HOME / REWIND_HOME / EVOLVE_HOME
with temporary directories and never touches the real stores.
"""
from __future__ import annotations

import os
import shlex
import shutil
import sys
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from test_evolve import EvolveTestBase  # noqa: E402


def _find_real_bin(name: str, env_key: str) -> str | None:
    candidates = [os.environ.get(env_key)]
    found = shutil.which(name)
    if found:
        candidates.append(found)
    candidates.append(str(Path.home() / ".local" / "bin" / name))
    candidates.append(str(Path.home() / "projektid" / name / f"{name}.py"))
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(candidate)
    return None


REAL_MEMO = _find_real_bin("memo", "EVOLVE_REAL_MEMO_BIN")
REAL_REWIND = _find_real_bin("rewind", "EVOLVE_REAL_REWIND_BIN")


class RealCliIntegrationTests(EvolveTestBase):
    def _use_real_bin(self, name: str, binary: str) -> None:
        wrapper = self.bin_dir / name
        wrapper.write_text(
            f"#!/bin/sh\nexec {shlex.quote(binary)} \"$@\"\n",
            encoding="utf-8",
        )
        wrapper.chmod(0o755)
        key = f"{name.upper()}_BIN"
        self.env[key] = str(wrapper)
        os.environ[key] = str(wrapper)

    @unittest.skipUnless(REAL_MEMO, "real memo CLI not installed")
    def test_real_memo_pref_contract_with_profile(self) -> None:
        self._use_real_bin("memo", REAL_MEMO or "")
        self.memo("pref", "set", "evolve-real-integration", "Real memo rule", "--json")
        prof = self.evolve_json("profile", cwd=self.work)
        self.assertEqual(prof["preferences"]["source"], "memo")
        prefs = prof["preferences"]["preferences"]
        self.assertTrue(any(
            p.get("key") == "evolve-real-integration" and p.get("body") == "Real memo rule"
            for p in prefs
        ))
        self.memo("pref", "remove", "evolve-real-integration", "--scope", "global", "--json")
        prof2 = self.evolve_json("profile", cwd=self.work)
        self.assertFalse(any(
            p.get("key") == "evolve-real-integration"
            for p in prof2["preferences"].get("preferences", [])
        ))

    @unittest.skipUnless(REAL_REWIND, "real rewind CLI not installed")
    def test_real_rewind_checkpoint_drifts_evolve_trust(self) -> None:
        self._use_real_bin("rewind", REAL_REWIND or "")
        self.evolve_json("workstream", "create", "Real RW", "--key", "real-rw",
                         "--objective", "Real rewind", "--session", "ses_real_rw")
        self.evolve_json("snapshot", "--session", "ses_real_rw")
        time.sleep(0.02)
        self.rewind("save", str(self.work / "a.txt"), "--session", "ses_real_rw",
                    "-m", "real integration checkpoint")
        ctx = self.evolve_json("_context", "--session", "ses_real_rw2", "--mode", "first",
                               "--query", "real-rw")
        self.assertTrue(ctx["attached"])
        self.assertEqual(ctx["trust"]["level"], "low")
        self.assertTrue(ctx["trust"]["drift"]["rewind"])


if __name__ == "__main__":
    unittest.main()
