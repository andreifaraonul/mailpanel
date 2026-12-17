#!/usr/bin/env bash
# Builds dist/mailpanel-setup.sh: one self-contained installer file (wizard + embedded application).
set -euo pipefail
cd "$(dirname "$0")"
ROOT=$(pwd)
OUT="$ROOT/dist/mailpanel-setup.sh"
mkdir -p "$ROOT/dist"
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
mkdir -p "$STAGE/mailpanel"
cp -r app bin install.sh VERSION "$STAGE/mailpanel/"
find "$STAGE" -name '__pycache__' -prune -exec rm -rf {} +
find "$STAGE" -type f \( -name '*.py' -o -name '*.sh' -o -name '*.html' -o -name '*.css' -o -name '*.js' -o -name '*.svg' -o -path '*/bin/*' \) -exec sed -i 's/\r$//' {} +
{
  sed 's/\r$//' setup.sh
  echo "__MAILPANEL_PAYLOAD__"
  tar czf - -C "$STAGE" mailpanel | base64
} > "$OUT"
chmod +x "$OUT"
echo "Installer creat: $OUT ($(du -h "$OUT" | cut -f1))"
