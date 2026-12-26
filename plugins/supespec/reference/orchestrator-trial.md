# Orchestrator Trial and Wave-Boundary Ledger

On-demand, operator-run protocol. No code. Every saving here is model-based or a hypothesis, not measured.

## (a) The ledger at each wave boundary

The ledger is current at every wave boundary, so an automatic compaction loses nothing. A retro of one
long build showed recovery works from a current ledger. The controller neither runs nor asks for a compaction; this adds no stop and no step.

## (b) The Sonnet orchestrator trial

Run `supespec:orchestrator-sonnet` as the session agent: `claude --agent supespec:orchestrator-sonnet`. An `--agent` session has only the agent's tools (no AskUserQuestion), so use it only for a run that asks the operator nothing.
It then is the main conversation and uses the main-conversation cache lifetime.
Parallel streams are separate main sessions, one per worktree, started in tmux as plain `claude` sessions with a prompt that starts `/supespec:flow <args>`; never `--agent` (that session has only the agent's tools and no AskUserQuestion) and never a subagent, because a subagent stream re-writes its cache after every 5-minute idle (the measured case was $3.25 of $6.31).

Cache: run it only as the main agent. A subagent orchestrator gets the 5-minute cache, and the re-write
cost cancels most of the saving. The 1h subagent lifetime (`CLAUDE_CODE_SUBAGENT_PROMPT_CACHE_TTL`,
v2.1.242+; docs: https://code.claude.com/docs/en/sub-agents) is not used: the operator dropped it on
2026-11-21, after the review-cost research measured a net loss (+$7.9 in cache writes against $3.55
saved on 20 review transcripts).

## (c) Measure the trial

Measure the trial run and a run without it on the same observations (tokens by kind, turns, wall time,
review findings), so the numbers compare like for like.
