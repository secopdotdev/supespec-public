# Plan: load-bearing

### Task 1: Core store

Purpose: the base that three later tasks use.

**Files:** Create `lib/store.py`

Produces: `alpha_open(path)`, `AlphaBusy`.

### Task 2: First user

Purpose: first user of the store.

**Files:** Create `lib/user_a.py`

Consumes: `alpha_open` from the core store.

### Task 3: Second user

Purpose: second user of the store.

**Files:** Create `lib/user_b.py`

Consumes: `AlphaBusy`.

### Task 4: Third user

Purpose: third user of the store.

**Files:** Create `lib/user_c.py`

Consumes: `alpha_open`.

### Task 5: Fail-closed reader

Purpose: a reader that stays fail-closed when its input is damaged.

**Files:** Create `lib/reader.py`

- [ ] **Step 1: Failing test.**

### Task 6: Atomic writer

Purpose: write the file atomically.

**Files:** Create `lib/writer.py`

- [ ] **Step 1: Failing test.**

### Task 7: Name used in the body only

Purpose: nothing here consumes the store.

**Files:** Create `lib/body.py`

- [ ] **Step 1: Failing test.** The text mentions alpha_open in this step, but no Consumes line names it.

### Task 8: Produces a name another task only mentions

Purpose: names a helper.

**Files:** Create `lib/beta.py`

Produces: `beta_call(x)`.

### Task 9: Near miss

Purpose: names something close.

**Files:** Create `lib/near.py`

Consumes: `beta_caller`.

### Task 10: Earlier consumer

Purpose: nothing.

**Files:** Create `lib/early.py`

Consumes: `beta_call`.
