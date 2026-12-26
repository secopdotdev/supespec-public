# Made-up plan, part 2 (writes): only the Files and Consumes lines, with the shapes a long plan uses


### Task 1: Ratchet gate over every `limited_http` call site, and the duplicate `request` removed (A2)

**Files:**
- Modify: `src/limited_http.py` (delete the first `request` definition, gap 1: `:12-17`; keep `:41-48`)
- Create: `tests/test_limited_http_call_sites.py`

### Task 2: Write verification routes from the vendor docs (research, no code)

**Files:**
- Create: `docs/research/2026-11-19-write-verification-routes.md`

### Task 3: One write verdict on plan 1's classifier (A8)

**Files:**
- Modify: `src/net/http_outcome.py`
- Modify: `src/net/http_fetch.py` (export the two header parsers it already has: `_retry_after`, `_reset_signals` → public names, old names kept as aliases)
- Modify: `src/app/settings_registry.py` (three settings above)
- Create: `tests/test_http_outcome_writes.py`
- Consumes: `FetchResult` (`src/net/http_fetch.py`), `classify(result, *, host_class, now) -> Outcome`.

### Task 4: Order export on the write verdict, with a lookup before any in-doubt retry (G3, A6, A8, gaps 4-7)

**Files:**
- Modify: `src/write_outcome.py` (`definitive_failure`/`classify` become a thin call to `write_verdict`; delete `AMBIGUOUS_HTTP_STATUSES`)
- Modify: `src/steps/order_retry.py` (its alias of `AMBIGUOUS_HTTP_STATUSES` at `:63`; hard-fail scheduling at `_revert` `:84-87`, `:174-175`)
- Modify: `src/export.py` (`_attempt` `:38-40`, `_prepare` `:66-67`, `_check_rows` `:70`, `_matches_self` `:51-52`)
- Test: `tests/test_write_outcome.py`, `tests/test_export.py`, `tests/test_order_retry_export.py`, `tests/test_order_gated_export.py`
- Consumes: Task 3 `result_from_reply`, `write_verdict`, `hard_fail_wait_s`; `notice.raise_notice(out_dir, config, level=, outcome=, title=, detail=, now=, ...)` (as `doubt_tick.py:39-41` calls it).

### Task 5: Stock client: one write by default, 401 clears the token, no POST redirects, token refresh classified (G9, A1 rows 13 and 15, gaps 5, 8-10)

**Files:**
- Modify: `src/stock_client.py` (`put_stock` default `retry=False` at `:18`; `_request_with_retry` `:10`, `:12`, `:14`, `:15`)
- Modify: `src/notifier.py` (`:22`, `:17-26` pass `retry=False` or use `write_outcome.call_writer`)
- Modify: `scripts/stock-live-check.py` (`:69-78` passes `retry=False`)
- Test: `tests/test_stock_client.py`, `tests/test_stock_ratelimit_routing.py`, `tests/test_notifier.py`
- Consumes: Task 3 `result_from_reply`, `classify`.

### Task 6: Shop API writes on the write verdict, verify then retry once (A8, rows 23-26, gaps 11-14)

**Files:**
- Modify: `src/write_queue.py` (`dispatch_write` `:25-31`; upload steps in `_write_item` `:117`, `_write_bundle` `:128`, `_write_document` `:137`)
- Modify: `src/shop_client.py` (`create_item` `:52` upload step raises `UploadNotAccepted`; add the authenticated read functions Task 2 names, e.g. `read_item(ref) -> dict | None`)
- Modify: `src/app/shop_public_read.py`, `src/app/verify_unknown.py` (verification order: authenticated read first, public lookup after)
- Modify: `src/steps/undo_run.py` (`_classify` `:38-60`: 404/410 → `ok`)
- Modify: `src/app/shop_guardrails.py` (`:85-86` row text), `src/app/settings_registry.py` (`:861-862` text), `src/app/doubt_tick.py` (`:13-17` notice text)
- Test: `tests/test_write_queue.py`, `tests/test_shop_live.py`, `tests/test_shop_public_read.py`, `tests/test_undo.py`, `tests/test_shop_guardrails.py`
- Consumes: Task 2 routes table; Task 3 `write_verdict`, `hard_fail_wait_s`; `notice.raise_notice`.

### Task 7: Shop token calls and the pacer's Retry-After (A1 rows 20-21, G1, gaps 15-16)

**Files:**
- Modify: `src/shop_client.py` (`exchange_code` `:32-33`, `:39-40`; `refresh_access_token` `:102`, `:105-106`)
- Modify: `src/shop_live.py` (`_retry_after_seconds` `:41-42`)
- Test: `tests/test_shop_client.py`, `tests/test_shop_live.py`, `tests/test_shop_token.py`
- Consumes: Task 3 exported `retry_after` parser.

### Task 8: Ratchet entries and the docs follow the build

**Files:**
- Modify: `tests/test_limited_http_call_sites.py` (`CALL_SITES` for any write site Tasks 4-7 moved)
- Modify: `docs/invariants.md` (the write classes and retry rules, A8, in at most 8 lines), `progress.md` (handler row: plan 2 of 3)
