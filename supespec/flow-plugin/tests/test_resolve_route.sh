#!/usr/bin/env bash
# supespec routing resolver, schema 2: plugins/supespec/routing/resolve-route with its default map and the
# OPTIONAL override map <git root>/.supespec/routing-map.json. Hermetic: HOME and every repo are scratch.
# Every seat is an inline {agent, model, effort}; the plugin ships the supespec:<name> agents under agents/.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../../../" && pwd)"
RR="$REPO_ROOT/plugins/supespec/routing/resolve-route"
DEFMAP="$REPO_ROOT/plugins/supespec/routing/default-map.json"
FAILED=0
pass() { echo "PASS: $1"; }
fail() { echo "FAIL: $1"; FAILED=1; }

TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
export HOME="$TMP/home"; mkdir -p "$HOME/.claude/agents"
unset CLAUDE_CODE_EFFORT_LEVEL CLAUDE_CODE_SUBAGENT_MODEL
REPO="$TMP/repo"; mkdir -p "$REPO"; git -C "$REPO" init -q
OVR="$REPO/.supespec/routing-map.json"

# expect NAME WANT_RC WANT_STDOUT CMD... : run CMD in $REPO, compare exit code and stdout
expect() {
    local name=$1 want_rc=$2 want_out=$3; shift 3
    local out rc
    out=$(cd "$REPO" && "$@" 2>"$TMP/err"); rc=$?
    if [ "$rc" -eq "$want_rc" ] && [ "$out" = "$want_out" ]; then pass "$name"
    else fail "$name (rc=$rc want $want_rc; stdout='$out' want '$want_out'; stderr: $(tr '\n' ' ' < "$TMP/err"))"; fi
}
# errhas NAME PATTERN : the stderr of the last expect matches
errhas() { if grep -Eq -- "$2" "$TMP/err"; then pass "$1"; else fail "$1 (stderr: $(tr '\n' ' ' < "$TMP/err"))"; fi; }
override() { mkdir -p "$REPO/.supespec"; printf '%s\n' "$1" > "$OVR"; }
no_override() { rm -rf "$REPO/.supespec"; }

# 1. The default map: every tier and seat resolves to a shipped supespec agent with model and effort, no fallback.
n=0; bad=""
for t in T1 T2 T3 T4; do for s in start review round4 root-cause; do
    l=$(cd "$REPO" && bash "$RR" "$t" "$s" 2>/dev/null) || { bad="$bad $t/$s(rc)"; continue; }
    echo "$l" | grep -Eq '^supespec:[a-z-]+ model=(haiku|sonnet|opus) effort=(low|medium|high)$' || bad="$bad $t/$s($l)"
    n=$((n+1))
done; done
if [ "$n" -eq 16 ] && [ -z "$bad" ]; then pass "default map: 16 tier seats resolve to supespec agents"; else fail "default map: $n resolved, bad:$bad"; fi

expect "T2 start is executor-sonnet medium" 0 "supespec:executor-sonnet model=sonnet effort=medium" bash "$RR" T2 start
errhas "the route line names the default source" '^route: tier=T2 seat=start agent=supespec:executor-sonnet model=sonnet effort=medium source=default'
expect "T1 start is executor-sonnet medium" 0 "supespec:executor-sonnet model=sonnet effort=medium" bash "$RR" T1 start
expect "T3 start is executor-sonnet medium" 0 "supespec:executor-sonnet model=sonnet effort=medium" bash "$RR" T3 start
expect "T4 start is executor-sonnet high" 0 "supespec:executor-sonnet model=sonnet effort=high" bash "$RR" T4 start
for t in T1 T2 T3 T4; do
    expect "$t review is reviewer-sonnet medium" 0 "supespec:reviewer-sonnet model=sonnet effort=medium" bash "$RR" $t review
    expect "$t round4 is executor-sonnet high" 0 "supespec:executor-sonnet model=sonnet effort=high" bash "$RR" $t round4
    expect "$t failed-review is no longer a seat" 2 "" bash "$RR" $t failed-review
    expect "$t root-cause is auditor-opus opus medium" 0 "supespec:auditor-opus model=opus effort=medium" bash "$RR" $t root-cause
done
# round5 is not a seat any step uses: the resolver rejects it, and a map that still carries it is an unknown key.
expect "round5 is no longer a seat" 2 "" bash "$RR" T2 round5
errhas "the round5 refusal lists the real seats" 'seat must be start, review, round4 or root-cause'
if [ "$(grep -c round5 "$DEFMAP")" -eq 0 ]; then pass "default map carries no round5 seat"; else fail "default map carries a round5 seat"; fi
override "$(jq '.tiers.T2.round5 = {agent:"supespec:executor-sonnet",model:"sonnet",effort:"high"}' "$DEFMAP")"
expect "an override carrying round5 is rejected" 2 "" bash "$RR" T2 start
errhas "the override's round5 is named an unknown key" 'tier T2 unknown key: round5'
no_override
expect "review gate boundary is reviewer-sonnet high" 0 "supespec:reviewer-sonnet model=sonnet effort=high" bash "$RR" T1 review --boundary gate
expect "review security boundary is reviewer-sonnet high" 0 "supespec:reviewer-sonnet model=sonnet effort=high" bash "$RR" T4 review --boundary security
expect "review consumers 3 is reviewer-sonnet medium" 0 "supespec:reviewer-sonnet model=sonnet effort=medium" bash "$RR" T3 review --consumers 3
expect "research kind start is researcher-sonnet low" 0 "supespec:researcher-sonnet model=sonnet effort=low" bash "$RR" T2 start --kind research
expect "research kind review is reviewer-sonnet medium" 0 "supespec:reviewer-sonnet model=sonnet effort=medium" bash "$RR" T2 review --kind research
expect "research kind round4 is executor-sonnet high" 0 "supespec:executor-sonnet model=sonnet effort=high" bash "$RR" T2 round4 --kind research
expect "diagnosis kind start is debugger-sonnet high" 0 "supespec:debugger-sonnet model=sonnet effort=high" bash "$RR" T2 start --kind diagnosis
errhas "a kind shows on the route line" 'kind=diagnosis'
expect "diagnosis kind review is the tier's seat" 0 "supespec:reviewer-sonnet model=sonnet effort=medium" bash "$RR" T2 review --kind diagnosis
expect "flow plan-writer exits 2 with the removed-seat message" 2 "" bash "$RR" flow plan-writer
errhas "the removed-seat message names 0.4.0" '^error: the plan writer seat was removed in 0.4.0; the main session writes plans'
expect "flow plan-check is lookup-haiku haiku medium" 0 "supespec:lookup-haiku model=haiku effort=medium" bash "$RR" flow plan-check
expect "limits prints both numbers" 0 "max_parallel=5 wait_cap_seconds=170" bash "$RR" limits

# 2. The map subcommand prints the merged map (schema 2); the default alone equals the shipped file.
out=$(cd "$REPO" && bash "$RR" map 2>/dev/null)
if [ "$(jq -S . <<<"$out" 2>/dev/null)" = "$(jq -S . "$DEFMAP")" ] && [ "$(jq .schema <<<"$out")" = 2 ]; then pass "map prints the default map, schema 2"; else fail "map output differs from the default map"; fi

# 3. Policy facts in the shipped map: every agent is shipped, no Haiku above medium, Opus only on opus_seats,
#    every review seat reviewer-sonnet: review and review_consumers3 at Sonnet medium, the others high.
miss=""; for a in $(jq -r '.agents | keys[]' "$DEFMAP"); do [ -f "$REPO_ROOT/plugins/supespec/agents/${a#supespec:}.md" ] || miss="$miss $a"; done
[ -z "$miss" ] && pass "every agent in the map has a file under agents/" || fail "agents without a file:$miss"
[ "$(jq '.agents | length' "$DEFMAP")" -eq 9 ] && pass "the map's agents object lists 9 agents" || fail "agents object does not list 9 agents"
seats=$(jq -c '[ (.tiers | to_entries[] | .value | to_entries[] | {k: .key, v: .value}),
                 (.kinds | to_entries[] | .value | to_entries[] | {k: .key, v: .value}),
                 (.flow | to_entries[] | {k: .key, v: .value}) ]' "$DEFMAP")
[ "$(jq '[.[] | select(.v.model == "haiku" and (.v.effort | IN("high","xhigh","max")))] | length' <<<"$seats")" -eq 0 ] && pass "no Haiku seat above medium" || fail "a Haiku seat above medium"
[ "$(jq -c '.opus_seats' "$DEFMAP")" = '["root-cause"]' ] && pass "opus_seats holds root-cause only" || fail "opus_seats wrong"
[ "$(jq -c --argjson o "$(jq .opus_seats "$DEFMAP")" '[.[] | select(.v.model == "opus") | .k] | map(select(. as $k | $o | index($k) | not))' <<<"$seats")" = '[]' ] && pass "Opus appears only on opus_seats" || fail "an Opus seat outside opus_seats"
[ "$(jq -c '[.tiers[].review | [.agent,.model,.effort]] | unique' "$DEFMAP")" = '[["supespec:reviewer-sonnet","sonnet","medium"]]' ] && pass "every tier review seat is reviewer-sonnet medium" || fail "a tier review seat differs"
[ "$(jq -c '[.tiers[] | (.review_gate, .review_risk) | values | [.agent,.model,.effort]] | unique' "$DEFMAP")" = '[["supespec:reviewer-sonnet","sonnet","high"]]' ] && pass "gate and risk seats stay reviewer-sonnet high" || fail "a gate or risk seat differs"
[ "$(jq '.agents | has("supespec:executor-opus")' "$DEFMAP")" = true ] && [ "$(jq '[.. | objects | select(.agent? == "supespec:executor-opus")] | length' "$DEFMAP")" -eq 0 ] && pass "executor-opus has an agent entry and no seat" || fail "executor-opus seat or entry wrong"
[ "$(jq -c '.kinds.diagnosis | keys' "$DEFMAP")" = '["start"]' ] && pass "kinds.diagnosis defines start only" || fail "kinds.diagnosis keys wrong"
[ "$(jq 'has("builtin")' "$DEFMAP")" = false ] && pass "the builtin object is gone" || fail "builtin object still present"

# 4. Override: deep-merged per field; the route line says source=project; limits retune with no other edit.
override '{"tiers":{"T3":{"start":{"effort":"high"}}}}'
expect "an override changes one field of one seat" 0 "supespec:executor-sonnet model=sonnet effort=high" bash "$RR" T3 start
errhas "the override shows source=project" 'source=project'
expect "the other fields of that seat stay" 0 "supespec:executor-sonnet model=sonnet effort=medium" bash "$RR" T2 start
override '{"limits":{"max_parallel":8}}'
expect "an override retunes max_parallel" 0 "max_parallel=8 wait_cap_seconds=170" bash "$RR" limits
override '{"limits":{"wait_cap_seconds":60,"max_parallel":1000}}'
expect "limits have no maximum" 0 "max_parallel=1000 wait_cap_seconds=60" bash "$RR" limits
override '{"tiers":{"T1":{"start":{"effort":"unpinned"}}}}'
expect "an unpinned effort omits the effort token on stdout" 0 "supespec:executor-sonnet model=sonnet" bash "$RR" T1 start
errhas "an unpinned effort still shows effort=unpinned on the route line" 'effort=unpinned source=project'
out=$(cd "$REPO" && bash "$RR" map 2>/dev/null); [ "$(jq -r .tiers.T1.start.effort <<<"$out")" = unpinned ] && pass "map prints the merged override" || fail "map does not show the merge"

# 4b. Review variants: each is selected when its condition holds (a distinct value per variant).
v() { printf '{"tiers":{"%s":{"%s":{"agent":"supespec:%s","model":"%s","effort":"%s"}}}}' "$1" "$2" "$3" "$4" "$5"; }
override "$(v T1 review_gate reviewer-sonnet sonnet low)"
expect "review --boundary gate selects review_gate" 0 "supespec:reviewer-sonnet model=sonnet effort=low" bash "$RR" T1 review --boundary gate
expect "plain review ignores review_gate" 0 "supespec:reviewer-sonnet model=sonnet effort=medium" bash "$RR" T1 review
override "$(v T1 review_risk reviewer-sonnet sonnet low)"
expect "review --boundary security selects review_risk" 0 "supespec:reviewer-sonnet model=sonnet effort=low" bash "$RR" T1 review --boundary security
expect "review --boundary irreversible selects review_risk" 0 "supespec:reviewer-sonnet model=sonnet effort=low" bash "$RR" T1 review --boundary irreversible
expect "review --boundary gate ignores review_risk" 0 "supespec:reviewer-sonnet model=sonnet effort=high" bash "$RR" T1 review --boundary gate
override "$(v T3 review_consumers3 reviewer-sonnet sonnet xhigh)"
expect "review --consumers 3 selects review_consumers3" 0 "supespec:reviewer-sonnet model=sonnet effort=xhigh" bash "$RR" T3 review --consumers 3
expect "review --consumers 2 ignores review_consumers3" 0 "supespec:reviewer-sonnet model=sonnet effort=medium" bash "$RR" T3 review --consumers 2
override "$(v T2 failed_review reviewer-sonnet sonnet max)"
expect "an override carrying failed_review still resolves" 0 "supespec:reviewer-sonnet model=sonnet effort=medium" bash "$RR" T2 review
errhas "the ignored failed_review is noted" 'NOTE: failed_review is no longer a seat'
override "$(v T2 root-cause reviewer-sonnet sonnet low)"
expect "root-cause reads the root-cause key" 0 "supespec:reviewer-sonnet model=sonnet effort=low" bash "$RR" T2 root-cause
no_override

# 4c. Limits print as whole numbers; floats and exponent forms are rejected with a message.
for bad in '8.0' '1e3' '1e400' '2.5' '-1'; do
    override "{\"limits\":{\"max_parallel\":$bad}}"
    expect "limits max_parallel $bad is rejected" 2 "" bash "$RR" limits
    errhas "limits $bad rejection names whole number" 'whole number'
done
no_override

# 5. A seat may name a user-defined bare agent (found in .claude/agents/) or another plugin's scoped name.
override '{"tiers":{"T2":{"start":{"agent":"my-impl","model":"sonnet","effort":"low"}}}}'
expect "an undefined bare agent exits 3" 3 "" bash "$RR" T2 start
printf -- '---\nname: my-impl\ndescription: stub\nmodel: sonnet\n---\nstub\n' > "$HOME/.claude/agents/my-impl.md"
expect "a user-defined bare agent is selected with the seat's model and effort" 0 "my-impl model=sonnet effort=low" bash "$RR" T2 start
override '{"tiers":{"T2":{"start":{"agent":"other:thing","model":"sonnet","effort":"low"}}}}'
expect "another plugin's scoped name is passed through unchecked" 0 "other:thing model=sonnet effort=low" bash "$RR" T2 start
override '{"tiers":{"T2":{"start":{"agent":"supespec:no-such-agent"}}}}'
expect "an unshipped supespec agent falls back visibly" 0 "general-purpose model=sonnet effort=medium" bash "$RR" T2 start
errhas "the fallback says which agent is missing" 'NOTE:.*supespec:no-such-agent'
errhas "the fallback route line carries fallback-for=" 'fallback-for=supespec:no-such-agent'
no_override

# 6. The fallback when the plugin ships no agent files: a copy of the resolver with no agents/ beside it.
mkdir -p "$TMP/plug/routing"; cp "$RR" "$DEFMAP" "$TMP/plug/routing/"
expect "missing agent file: visible general-purpose fallback pinned to the seat's model and effort" 0 "general-purpose model=sonnet effort=medium" bash "$TMP/plug/routing/resolve-route" T2 start
errhas "missing agent file: NOTE line" 'NOTE:.*supespec:executor-sonnet'
errhas "missing agent file: fallback-for on the route line" 'fallback-for=supespec:executor-sonnet'
override '{"tiers":{"T2":{"start":{"effort":"unpinned"}}}}'
expect "missing agent file with unpinned effort omits the effort token" 0 "general-purpose model=sonnet" bash "$TMP/plug/routing/resolve-route" T2 start
no_override
expect "missing agent file: root-cause pins opus medium" 0 "general-purpose model=opus effort=medium" bash "$TMP/plug/routing/resolve-route" T1 root-cause

# 7. A kind's own review seat must be a stronger model, or the same model at strictly higher effort, than the kind's start.
override '{"kinds":{"research":{"review":{"agent":"supespec:reviewer-sonnet","model":"sonnet","effort":"low"}}}}'
expect "a kind review at the start's model and effort is rejected" 2 "" bash "$RR" T2 review --kind research
errhas "the rejection names the kind seat" 'kinds.research.review'
override '{"kinds":{"research":{"review":{"agent":"supespec:reviewer-sonnet","model":"opus","effort":"low"}}}}'
expect "a kind review on a stronger model is accepted" 0 "supespec:reviewer-sonnet model=opus effort=low" bash "$RR" T2 review --kind research
no_override

# 8. Map errors exit 2 and name the problem; nothing is ignored silently.
override '{"schema":1,"tiers":{"T1":{"start":"exec-haiku-med"}}}'
expect "a schema-1 override is rejected" 2 "" bash "$RR" T1 start
errhas "the schema-1 rejection says schema" 'schema'
override '{"builtin":{"exec-haiku-med":{"model":"haiku","effort":"medium"}},"tiers":{"T3":{"start":"exec-sonnet-med"}}}'
expect "a schema-1-shaped override without a schema key is rejected" 2 "" bash "$RR" T1 start
errhas "the rejection names the schema-2 shape" 'schema-2 shape.*limits.*tiers.*\{agent, model, effort\}'
override '{"bogus":1}'
expect "an unknown top-level key is rejected" 2 "" bash "$RR" T1 start
errhas "the rejection names the key" 'bogus'
override '{"tiers":{"T9":{}}}'
expect "an unknown tier is rejected" 2 "" bash "$RR" T1 start
override '{"tiers":{"T1":{"start":{"agent":"Bad Name"}}}}'
expect "a bad agent name is rejected" 2 "" bash "$RR" T1 start
override '{"tiers":{"T1":{"start":{"model":"gpt"}}}}'
expect "a bad model is rejected" 2 "" bash "$RR" T1 start
override '{"tiers":{"T1":{"start":{"effort":"extreme"}}}}'
expect "a bad effort is rejected" 2 "" bash "$RR" T1 start
override '{"tiers":{"T1":{"start":"supespec:executor-haiku"}}}'
expect "a string seat (schema-1 shape) is rejected" 2 "" bash "$RR" T1 start
override '{"limits":{"max_parallel":0}}'
expect "max_parallel 0 is rejected" 2 "" bash "$RR" limits
override '{"limits":{"wait_cap_seconds":"fast"}}'
expect "a non-numeric wait cap is rejected" 2 "" bash "$RR" limits
override '{"opus_seats":"plan_writer"}'
expect "opus_seats must be an array" 2 "" bash "$RR" T1 start
override '{"agents":{"supespec:executor-sonnet":{"model":"gpt"}}}'
expect "a bad model in agents is rejected" 2 "" bash "$RR" T1 start
: > "$OVR"
expect "an empty override is rejected" 2 "" bash "$RR" T1 start
printf '{not json' > "$OVR"
expect "an unparseable override is rejected" 2 "" bash "$RR" T1 start
no_override

# 9. Usage errors exit 2.
expect "no arguments" 2 "" bash "$RR"
expect "unknown tier" 2 "" bash "$RR" T5 start
expect "unknown seat" 2 "" bash "$RR" T1 nonsense
expect "unknown flag" 2 "" bash "$RR" T1 start --bogus
expect "bad --kind" 2 "" bash "$RR" T1 start --kind weather
expect "bad --boundary" 2 "" bash "$RR" T1 review --boundary nope
expect "bad flow seat" 2 "" bash "$RR" flow nonsense
expect "flow takes no flags" 2 "" bash "$RR" flow plan-check --kind research
expect "limits takes no arguments" 2 "" bash "$RR" limits extra
expect "map takes no arguments" 2 "" bash "$RR" map extra

# 10. CLAUDE_CODE_EFFORT_LEVEL is surfaced, never silent.
out=$(cd "$REPO" && CLAUDE_CODE_EFFORT_LEVEL=low bash "$RR" T1 start 2>&1 >/dev/null)
echo "$out" | grep -q 'WARNING: CLAUDE_CODE_EFFORT_LEVEL=low' && pass "effort override env var is warned about" || fail "no warning for CLAUDE_CODE_EFFORT_LEVEL"

# 11. A worktree note: an untracked override in the main checkout is announced, never read.
MAIN="$TMP/main"; mkdir -p "$MAIN"; git -C "$MAIN" init -q
git -C "$MAIN" -c user.email=t@example.com -c user.name=T commit -q --allow-empty -m init
mkdir -p "$MAIN/.supespec"; echo '{"limits":{"max_parallel":9}}' > "$MAIN/.supespec/routing-map.json"
git -C "$MAIN" worktree add -q "$TMP/wt" -b wt 2>/dev/null
out=$(cd "$TMP/wt" && bash "$RR" limits 2>"$TMP/err")
[ "$out" = "max_parallel=5 wait_cap_seconds=170" ] && grep -q 'exists in the main checkout but not in this worktree' "$TMP/err" && pass "a main-checkout override is announced, not read" || fail "worktree note wrong: $out"

[ "$FAILED" -eq 0 ] && echo "ALL PASSED" || { echo "SOME FAILED"; exit 1; }
