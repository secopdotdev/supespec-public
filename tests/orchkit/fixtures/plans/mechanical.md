# Plan: mechanical edits

### Task 1: Regenerate the guidance file

Purpose: the guidance file is regenerated from its source.

**Files:** Modify `config/platform-guidance.yaml`

- [ ] **Step 1: Run** `python3 scripts/regen_guidance.py --write` to regenerate the file.
- [ ] **Step 2: Commit** the result.

### Task 2: Regenerate a file and edit source

Purpose: regenerate the guidance file and also change a source file by hand.

**Files:** Modify `config/platform-guidance.yaml`, `src/engine.py`

- [ ] **Step 1: Run** `python3 scripts/regen_guidance.py --write` to regenerate the file.
- [ ] **Step 2: Edit** `src/engine.py` by hand.

### Task 3: Copy the probe logs

Purpose: copy the probe logs into the evidence folder and add an index line.

**Files:** Create `docs/research/evidence/probe-a.txt`, Modify `docs/research/INDEX.md`

- [ ] **Step 1: Copy** the files.
- [ ] **Step 2: Add** one index line.

### Task 4: Copy a file into the source tree

Purpose: copy a helper into the source tree and add an index line.

**Files:** Create `src/helper_copy.py`, Modify `docs/research/INDEX.md`

- [ ] **Step 1: Copy** the file.
- [ ] **Step 2: Add** one index line.

### Task 5: Regenerate a file that submits

Purpose: regenerate the guidance file, which also changes how the submit step reads it.

**Files:** Modify `config/platform-guidance.yaml`

- [ ] **Step 1: Run** `python3 scripts/regen_guidance.py --write` to regenerate the file.

### Task 6: Update the roster pin

Purpose: the roster test pins a count; change it to the value the failing output shows.

**Files:** Modify `tests/test_platform_roster.py`

- [ ] **Step 1: Change** the pinned count.

### Task 7: Merge the docs

Purpose: resolve the merge in the docs.

**Files:** Modify `docs/notes.md`

- [ ] **Step 1: Keep** both sides' lines.

### Task 8: Rename a variable

Purpose: rename a variable across one module.

**Files:** Modify `src/engine.py`

- [ ] **Step 1: Rename.**

### Task 9: Mention of regeneration without a command

Purpose: the guidance file is regenerated at some point by somebody.

**Files:** Modify `config/platform-guidance.yaml`

- [ ] **Step 1: Edit** the file by hand.

### Task 10: Copy with code

Purpose: copy the helper into the docs and add an index line, then write a function.

**Files:** Create `docs/research/helper.md`

```python
def build_index(rows):
    return rows
```
