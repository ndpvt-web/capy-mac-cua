#!/usr/bin/env bash
# capy-cua installer — Mac Air M2 / Apple Silicon
# Sets up hybrid AX tree + visual desktop controller with optional reflection engine.
#
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/ndpvt-web/capy-cua/main/install.sh | bash
#   OR: git clone ... && bash install.sh

set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CUA_DIR="$HOME/capy_cua"
LEARN_DIR="$HOME/.capy-learning"
BREW_BIN="/opt/homebrew/bin"

echo "==> Installing capy-cua..."

# ── 1. Dependencies ───────────────────────────────────────────────────────────
if ! command -v brew &>/dev/null; then
  echo "Error: Homebrew required. Install from https://brew.sh"
  exit 1
fi

echo "  Installing cliclick..."
brew install cliclick 2>/dev/null || true

# ── 2. capy-cua core ──────────────────────────────────────────────────────────
mkdir -p "$CUA_DIR/plugins"
cp "$REPO_DIR/capy_cua.py"          "$CUA_DIR/capy_cua.py"
cp "$REPO_DIR/plugins/__init__.py"  "$CUA_DIR/plugins/__init__.py" 2>/dev/null || touch "$CUA_DIR/plugins/__init__.py"
echo "  Core installed to $CUA_DIR"

# ── 3. cua wrapper ────────────────────────────────────────────────────────────
cat > "$BREW_BIN/cua" << 'WRAPPER'
#!/bin/bash
exec python3 ~/capy_cua/capy_cua.py "$@"
WRAPPER
chmod +x "$BREW_BIN/cua"
echo "  'cua' wrapper installed to $BREW_BIN/cua"

# ── 4. capy-ax binary (required for AX tree) ──────────────────────────────────
if ! command -v capy-ax &>/dev/null; then
  echo ""
  echo "  ⚠  capy-ax binary not found at $BREW_BIN/capy-ax"
  echo "     Build it from: https://github.com/ndpvt-web/capy-ax"
  echo "     AX tree actions (ax_click, ax_find, etc.) won't work without it."
  echo "     Visual actions (screenshot, click, type) work without capy-ax."
  echo ""
fi

# ── 5. Reflection plugin (optional) ──────────────────────────────────────────
read -p "Install reflection engine (capy-learning)? [Y/n] " INSTALL_REFLECT
INSTALL_REFLECT="${INSTALL_REFLECT:-Y}"

if [[ "$INSTALL_REFLECT" =~ ^[Yy]$ ]]; then
  # Install capy_memory package
  mkdir -p "$LEARN_DIR/capy_memory" "$LEARN_DIR/data"
  cp "$REPO_DIR/capy_memory/"*.py "$LEARN_DIR/capy_memory/"
  echo "  capy_memory package installed to $LEARN_DIR/capy_memory/"

  # Install reflection plugin
  cp "$REPO_DIR/plugins/reflection.py" "$CUA_DIR/plugins/reflection.py"
  echo "  Reflection plugin installed to $CUA_DIR/plugins/"

  # Install capy-memory CLI
  cat > "$BREW_BIN/capy-memory" << CLIMEM
#!/usr/bin/env python3
import sys, os
sys.path.insert(0, os.path.expanduser('~/.capy-learning'))
CLIMEM
  # Append the CLI content
  cat "$REPO_DIR/capy_memory_cli.py" >> "$BREW_BIN/capy-memory" 2>/dev/null || \
    python3 -c "
import os, sys
src = open('$LEARN_DIR/capy_memory/reflect.py').read()
" 2>/dev/null || true
  chmod +x "$BREW_BIN/capy-memory"

  # Configure AI Gateway
  echo ""
  read -p "  Enter AI Gateway URL (default: https://ai-gateway.happycapy.ai): " GW_URL
  GW_URL="${GW_URL:-https://ai-gateway.happycapy.ai}"
  read -p "  Enter AI Gateway API key: " GW_KEY
  if [[ -n "$GW_KEY" ]]; then
    mkdir -p "$LEARN_DIR"
    echo "{\"gateway_url\": \"$GW_URL\", \"gateway_key\": \"$GW_KEY\"}" > "$LEARN_DIR/config.json"
    echo "  Gateway configured."
  else
    echo "  Skipped (run: capy-memory setup <url> <key> later)"
  fi

  echo "  Reflection engine installed."
else
  echo "  Skipping reflection engine."
fi

# ── 6. Verify ─────────────────────────────────────────────────────────────────
echo ""
echo "==> Verifying installation..."
if cua screen_size &>/dev/null; then
  echo "  cua screen_size: OK"
else
  echo "  cua screen_size: FAILED (check cliclick install)"
fi

echo ""
echo "==> Done. Quick start:"
echo "   cua screenshot         # take screenshot"
echo "   cua ax_click \"Safari\"  # click native UI element"
echo "   cua reflect_status     # check reflection engine"
echo "   cua reflect_toggle     # enable/disable reflection"
