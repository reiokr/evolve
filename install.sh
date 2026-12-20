#!/usr/bin/env bash
# Install evolve for the current user:
#   ~/.local/bin/evolve                       -> <repo>/evolve.py (symlink)
#   ~/.config/opencode/plugin/evolve.ts       <- <repo>/plugin/evolve.ts (copy)
#   ~/.config/opencode/evolve.md              <- <repo>/evolve.md (copy)
#
# The plugin is copied (not symlinked): OpenCode's plugin loader caches
# imported modules by path, so a symlink masks edits during hot reload.
# Re-run this script after changing plugin/evolve.ts.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="${HOME}/.local/bin"
CFG_DIR="${HOME}/.config/opencode"
PLUGIN_DIR="${CFG_DIR}/plugin"
STAMP="$(date +%Y%m%d-%H%M%S)"

mkdir -p "$BIN_DIR" "$PLUGIN_DIR"
chmod +x "$ROOT/evolve.py"

ln -sfn "$ROOT/evolve.py" "$BIN_DIR/evolve"
echo "linked:  $BIN_DIR/evolve -> $ROOT/evolve.py"

SRC="$ROOT/plugin/evolve.ts"
DST="$PLUGIN_DIR/evolve.ts"
if [ -f "$DST" ] && [ ! -L "$DST" ] && ! cmp -s "$SRC" "$DST"; then
  cp "$DST" "$DST.bak-$STAMP"
  echo "backup:  $DST.bak-$STAMP"
fi
rm -f "$DST"
cp "$SRC" "$DST"
echo "copied:  $DST (re-run install.sh after editing plugin/evolve.ts)"
echo "         OpenCode's plugin watcher reloads it automatically while running."

MD_SRC="$ROOT/evolve.md"
MD_DST="$CFG_DIR/evolve.md"
if [ -f "$MD_SRC" ]; then
  if [ -f "$MD_DST" ] && ! cmp -s "$MD_SRC" "$MD_DST"; then
    cp "$MD_DST" "$MD_DST.bak-$STAMP"
    echo "backup:  $MD_DST.bak-$STAMP"
  fi
  cp "$MD_SRC" "$MD_DST"
  echo "copied:  $MD_DST"
fi

if ! grep -q "/home/rk/.config/opencode/evolve.md" "${CFG_DIR}/opencode.jsonc" 2>/dev/null; then
  echo
  echo "NOTE: add \"/home/rk/.config/opencode/evolve.md\" to instructions in"
  echo "      ${CFG_DIR}/opencode.jsonc (back it up first), then run: opencode reload"
fi

case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) echo "note: $BIN_DIR is not on PATH — add it to use \`evolve\` directly." ;;
esac

echo
echo "Try it:"
echo "  evolve status"
echo "  evolve workstream create memo-database --objective \"Develop memory storage\" --session ses_123"
echo "  evolve resume --workstream memo-database"
echo "  evolve snapshot --session ses_123"
