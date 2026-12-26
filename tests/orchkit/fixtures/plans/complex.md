# Plan: complexity markers

### Task 1: Ten tests

Purpose: a task that lists ten test functions.

**Files:** Create `lib/ten.py`

```python
def test_one(): ...
def test_two(): ...
def test_three(): ...
def test_four(): ...
def test_five(): ...
def test_six(): ...
def test_seven(): ...
def test_eight(): ...
def test_nine(): ...
def test_ten(): ...
```

### Task 2: Nine tests

Purpose: a task that lists nine test functions.

**Files:** Create `lib/nine.py`

```python
def test_one(): ...
def test_two(): ...
def test_three(): ...
def test_four(): ...
def test_five(): ...
def test_six(): ...
def test_seven(): ...
def test_eight(): ...
def test_nine(): ...
```

### Task 3: Shared helper with two consumers

Purpose: a helper used twice later.

**Files:** Create `lib/helper.py`

Produces: `shared_helper(value)`.

### Task 4: First consumer

Purpose: use the helper.

**Files:** Create `lib/use_a.py`

Consumes: `shared_helper` from the helper task.

### Task 5: Second consumer

Purpose: use the helper again.

**Files:** Create `lib/use_b.py`

Consumes: `shared_helper` from the helper task.

### Task 6: Helper with one consumer

Purpose: a helper used once later.

**Files:** Create `lib/single.py`

Produces: `single_helper(value)`.

### Task 7: Only consumer

Purpose: use the single helper.

**Files:** Create `lib/use_single.py`

Consumes: `single_helper`.

### Task 8: Three source files

Purpose: touch three source files.

**Files:** Modify `src/one.py`, `src/two.py`, `src/three.py`

- [ ] **Step 1: Change the three files.**

### Task 9: Two source files and a test

Purpose: touch two source files and one test file.

**Files:** Modify `src/one.py`, `src/two.py`, `tests/test_two.py`

- [ ] **Step 1: Change the files.**

### Task 10: Line ranges and braces count as files

Purpose: three source files named with a line range and a brace group.

**Files:** Modify `src/one.py:10-40`, `src/{two,three}.py`

- [ ] **Step 1: Change the files.**
