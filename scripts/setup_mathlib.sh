#!/usr/bin/env bash
set -euo pipefail

# Initialize a zero-.env default Mathlib 4 workspace matching local Lean 4.19.0
# using precompiled .olean caches (never compiles Mathlib from source).
TARGET_DIR="${1:-$HOME/.math-agent/lean-mathlib}"
mkdir -p "$TARGET_DIR"

echo "Setting up Mathlib 4 (v4.19.0) workspace at: $TARGET_DIR"
printf 'leanprover/lean4:v4.19.0\n' > "$TARGET_DIR/lean-toolchain"

cat > "$TARGET_DIR/lakefile.toml" <<'EOF'
name = "math_agent_mathlib"
defaultTargets = ["MathAgentMathlib"]

[[require]]
name = "mathlib"
git = "https://github.com/leanprover-community/mathlib4.git"
rev = "v4.19.0"

[[lean_lib]]
name = "MathAgentMathlib"
EOF

if [ ! -f "$TARGET_DIR/MathAgentMathlib.lean" ]; then
  printf '%s\n' "-- Math-Agent default Mathlib 4 workspace" > "$TARGET_DIR/MathAgentMathlib.lean"
fi

cd "$TARGET_DIR"
echo "-> Updating Mathlib manifest (v4.19.0)..."
lake update mathlib

echo "-> Downloading precompiled Mathlib .olean cache..."
if ! lake exe cache get; then
  CACHE_BIN="$TARGET_DIR/.lake/packages/mathlib/.lake/build/bin/cache"
  if [ "$(uname -s)" = "Darwin" ] && [ -f "$CACHE_BIN" ]; then
    echo "-> Applying macOS dyld SG_READ_ONLY compatibility fix on cache binary..."
    python3 - "$CACHE_BIN" <<'PYEOF'
import struct, sys
from pathlib import Path
p = Path(sys.argv[1])
data = bytearray(p.read_bytes())
magic, _, _, _, ncmds, _, _, _ = struct.unpack_from("<IIIIIIII", data, 0)
if magic == 0xFEEDFACF:
    off = 32
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", data, off)
        if cmd == 0x19:
            segname = data[off+8:off+24].split(b"\x00", 1)[0].decode()
            if segname == "__DATA_CONST":
                flags = struct.unpack_from("<I", data, off+68)[0]
                struct.pack_into("<I", data, off+68, flags | 0x10)
        off += cmdsize
    p.write_bytes(data)
PYEOF
    codesign -f -s - "$CACHE_BIN"
    lake exe cache get
  else
    exit 1
  fi
fi

echo "-> Running quick smoke check for Real (ℝ)..."
TMP_CHECK="$(mktemp -t math-agent-mathlib-XXXXXX.lean)"
trap 'rm -f "$TMP_CHECK"' EXIT
cat > "$TMP_CHECK" <<'EOF'
import Mathlib.Data.Real.Basic
#check (0 : ℝ)
EOF
lake env lean "$TMP_CHECK"

echo "Mathlib 4 workspace ready at: $TARGET_DIR"
du -sh "$TARGET_DIR"
