"""`flow-next --approval-check`: a price that is only test data raises no question; a price that may be spent still does."""
import os
import subprocess
from pathlib import Path

import pytest

FLOW_NEXT = Path(__file__).resolve().parents[1] / "plugins" / "supespec" / "skills" / "flow" / "scripts" / "flow-next"


def check(tmp_path: Path, body: str) -> subprocess.CompletedProcess:
    (tmp_path / "plan.md").write_text(f"# Plan\n\n### Task 1: Item\n\nTier: T1 easy - plain\n{body}\n", encoding="utf-8")
    env = {**os.environ, "HOME": str(tmp_path), "ORCHKIT_CONFIG": "", "GIT_CEILING_DIRECTORIES": str(tmp_path.parent)}
    return subprocess.run([str(FLOW_NEXT), "--approval-check", "plan.md"], cwd=tmp_path, env=env,
                          capture_output=True, text=True, timeout=60)


def fenced(lang: str, *lines: str, intro: str = "**Step 1: Write the failing test**") -> str:
    return "\n".join([intro, "", f"```{lang}", *lines, "```"])


TEST_DATA = {
    "python assert": fenced("python", "def test_format():", '    assert format_price(1250) == "$12.50"'),
    "python input": fenced("python", "def test_parse():", "    row = {'price': '$4.99'}", "    assert parse(row) == 499"),
    "a period in the literal": fenced("python", "def test_rate():", '    assert parse("$4/month") == (4, "month")'),
    "javascript expect": fenced("js", 'it("formats", () => {', "  expect(format(1250)).toBe('12.50 USD');", "});"),
    "typescript template": fenced("ts", "test('total', () => {", "  expect(total()).toBe(`€40`);", "});"),
    "go": fenced("go", "func TestTotal(t *testing.T) {", '\tcheck(t, Total(), "$7.50")', "}"),
    "json fixture": fenced("json", "{", '  "price": "$5.00"', "}", intro="Create `tests/fixtures/prices.json`:"),
    "bold intro": fenced("json", "{", '  "price": "$5.00"', "}", intro="**Create** `tests/fixtures/prices.json`:"),
    "list intro of a spec file": fenced("ts", "const row = { price: '$5.00' };", intro="- Test: `web/cart.spec.ts`:"),
    "indented block": "- [ ] test it\n\n   ```python\n   def test_x():\n       assert f() == \"$30\"\n   ```",
}


SHELL_VARIABLES = {
    "awk field in braces": fenced("sh", "awk '{print $1, $2}' list.txt", intro="Run:"),
    "quoted argument in a function": fenced("sh", 'f() { echo "$1"; }', intro="Add:"),
    "quoted argument": 'Pass "$1" through to the script.',
}


@pytest.mark.parametrize("name", [*TEST_DATA, *SHELL_VARIABLES])
def test_a_price_that_is_test_data_asks_nothing(tmp_path, name):
    done = check(tmp_path, {**TEST_DATA, **SHELL_VARIABLES}[name])
    assert done.returncode == 0, done.stdout + done.stderr
    assert "a price" not in done.stdout


SPENDING = {
    "prose": ("Register the domain for 12 USD.", "a price: 12"),
    "prose beside the same test literal": (
        "Take the 12 USD plan.\n\n" + fenced("python", "def test_x():", '    assert f() == "12 USD"'), "a price: 12"),
    "shell block": (fenced("bash", "curl -d 'amount=50 USD' https://api.example.com/charge", intro="Run:"),
                    "a price: 50"),
    "shell test": (fenced("sh", "def test_x", "assert '50 USD'"), "a price: 50"),
    "unlabelled block": (fenced("", "def test_x():", '    assert f() == "$50"'), "a price: 50"),
    "code that is not a test": (fenced("python", 'create_server(plan="$40/month")', intro="**Step 3: Implement**"),
                                "a price: 40"),
    "comment in a test": (fenced("python", "def test_x():", "    # needs the $20/month API key", "    assert f()"),
                          "a price: 20"),
    "comment with apostrophes": (fenced("python", "def test_x():", "    assert f()  # we'll keep the $20 plan's key"),
                                 "a price: 20"),
    "block comment": (fenced("js", "test('x', () => {", "  /* it's the $20 plan's key */", "});"), "a price: 20"),
    "unquoted in a test": (fenced("python", "def test_x():", "    assert total() == 0, f(), USD 20"), "a price: 20"),
    "a manifest that is not a fixture": (
        fenced("json", "{", '  "budget": "500 USD"', "}", intro="Create `infra/budget.json`:"), "a price: 500"),
    "a fixture path only mentioned": (
        fenced("json", "{", '  "budget": "500 USD"', "}", intro="Once tests/fixtures/a.json loads, use this:"), "a price: 500"),
    "unclosed block": ('```python\ndef test_x():\n    assert f() == "$60"', "a price: 60"),
    "production python with an assert": (
        fenced("python", "assert API_KEY", 'create_droplet(size="s", price="$96/month")', intro="**Step 3:**"),
        "a price: 96"),
    "production rust with an assert": (
        fenced("rust", "fn main() {", "    assert!(ready);", '    create_server("$96/month");', "}", intro="Add:"),
        "a price: 96"),
    "a browser script that confirms an order": (
        fenced("ts", "await expect(page.getByText('Confirm order $99')).toBeVisible();",
               "await page.getByText('Confirm order $99').click();", intro="Renew it with:"), "a price: 99"),
    "code that makes a test pass": (
        fenced("python", 'place_order(total="$40")', intro="Write the code that makes `tests/test_order.py`:"),
        "a price: 40"),
    "a spec manifest": (
        fenced("json", "{", '  "plan_price": "$96/month"', "}", intro="Create `infra/app.spec.json`:"), "a price: 96"),
    "a script named test_": (
        fenced("python", 'connect(plan="$96/month")', intro="Create `scripts/test_connection.py`:"), "a price: 96"),
    "comment over several lines": (
        fenced("js", "test('x', () => {", "  /* note", "     we'll keep the $20 plan's key", "  */", "});"),
        "a price: 20"),
    "a purchase inside a test": (fenced("python", "def test_x():", '    client.purchase(amount="$50")'), "purchas"),
    "one-line json": ('Send `{"budget": "$500"}` to the billing API.', "a price: 500"),
    "braces in prose": ("Raise the limit {to $96.50} for the account.", "a price: 96.50"),
}


@pytest.mark.parametrize("name", SPENDING)
def test_a_price_that_may_be_spent_still_needs_a_yes(tmp_path, name):
    body, named = SPENDING[name]
    done = check(tmp_path, body)
    assert done.returncode == 1, done.stdout + done.stderr
    assert "NOT-APPROVED T1 spend (" in done.stdout and named in done.stdout, done.stdout
