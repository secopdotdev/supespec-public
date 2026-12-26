#!/usr/bin/env bash
# supespec vendor-version reader: plugins/supespec/skills/flow/scripts/read-config reading plugins/supespec/config.toml.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../../../" && pwd)"
PLUGIN="$REPO_ROOT/plugins/supespec"
RC="$PLUGIN/skills/flow/scripts/read-config"
FAILED=0
pass() { echo "PASS: $1"; }
fail() { echo "FAIL: $1"; FAILED=1; }

TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
export CLAUDE_PLUGIN_ROOT="$PLUGIN"

# expect NAME WANT_OUT KEY... : reader must exit 0 and print exactly WANT_OUT
expect() {
    local name=$1 want=$2; shift 2
    local out rc
    out=$("$RC" "$@" 2>"$TMP/err"); rc=$?
    if [ "$rc" -eq 0 ] && [ "$out" = "$want" ]; then pass "$name"
    else fail "$name (rc=$rc stdout='$out' want '$want'; stderr: $(tr '\n' ' ' < "$TMP/err"))"; fi
}
# expect_fail NAME CMD... : must exit 1 (not 127 = missing reader) with a message on stderr
expect_fail() {
    local name=$1; shift
    local rc
    "$@" >"$TMP/out" 2>"$TMP/err"; rc=$?
    if [ "$rc" -eq 1 ] && [ -s "$TMP/err" ] && [ ! -s "$TMP/out" ]; then pass "$name"
    else fail "$name (rc=$rc stdout='$(cat "$TMP/out")' stderr='$(cat "$TMP/err")')"; fi
}

# Spec Kit seeds.
expect "speckit pin_sha equals the seeded value" "d56d88323baf6f7f993178bc23faf4f6d1623c4b" vendors.speckit.pin_sha
expect "speckit range is >=1.0.6 <2.0.0" ">=1.0.6 <2.0.0" vendors.speckit.range
expect "superpowers range is >=7.0.0 <8.0.0" ">=7.0.0 <8.0.0" vendors.superpowers.range
expect "speckit version is 1.0.6" "1.0.6" vendors.speckit.version
expect "superpowers version is 7.0.2" "7.0.2" vendors.superpowers.version

# Superpowers pin_sha: 40 hex, equal to the commit of tag v7.0.2 (peeled; the tag is annotated).
SP=$("$RC" vendors.superpowers.pin_sha 2>/dev/null)
if [[ "$SP" =~ ^[0-9a-f]{40}$ ]]; then pass "superpowers pin_sha is 40 hex"; else fail "superpowers pin_sha is 40 hex ('$SP')"; fi
if [ "$SP" = "22f0b463e7a5e579904dd6211a520321035526f7" ]; then pass "superpowers pin_sha equals the v7.0.2 tag commit"; else fail "superpowers pin_sha equals the v7.0.2 tag commit ('$SP')"; fi

# Failure modes
expect_fail "missing key exits nonzero with a message" "$RC" vendors.superpowers.nope
expect_fail "missing table exits nonzero with a message" "$RC" nope.version
expect_fail "no argument exits nonzero with a message" "$RC"
mkdir -p "$TMP/nofile" "$TMP/empty"; : > "$TMP/empty/config.toml"
expect_fail "missing file exits nonzero with a message" env CLAUDE_PLUGIN_ROOT="$TMP/nofile" "$RC" vendors.superpowers.version
expect_fail "empty file exits nonzero with a message" env CLAUDE_PLUGIN_ROOT="$TMP/empty" "$RC" vendors.superpowers.version

# Review Focus 5: plugin copy under a directory with a space, cwd elsewhere.
mkdir -p "$TMP/with space/plugin" "$TMP/elsewhere"
cp -R "$PLUGIN/." "$TMP/with space/plugin/"
out=$(cd "$TMP/elsewhere" && CLAUDE_PLUGIN_ROOT="$TMP/with space/plugin" "$TMP/with space/plugin/skills/flow/scripts/read-config" vendors.superpowers.version 2>"$TMP/err"); rc=$?
if [ "$rc" -eq 0 ] && [ "$out" = "7.0.2" ]; then pass "plugin root with a space, cwd elsewhere"; else fail "plugin root with a space, cwd elsewhere (rc=$rc out='$out' $(cat "$TMP/err"))"; fi

# README requirement sentence
n=$(grep -c 'Python 3.11' "$PLUGIN/README.md")
if [ "$n" -ge 1 ]; then pass "README states the Python 3.11 requirement"; else fail "README states the Python 3.11 requirement (count $n)"; fi

exit $FAILED
