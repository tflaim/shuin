import subprocess
import sys

import pytest

from tests.test_brief_lint import PROMPT, SCRIPT, SPEC, brief

PYTEST = "/opt/homebrew/bin/python3.14 -m pytest"
RUFF_CMD = (
    'export PATH=/opt/homebrew/bin:/usr/bin:/bin && T=$(mktemp -d) && cp -R . "$T/src"'
    ' && "$T/venv/bin/pip" install -q "pytest>=8" ruff "$T/src" && cd "$T/src"'
    ' && "$T/venv/bin/ruff" check --no-cache scripts/team_board.py && "$T/venv/bin/python" -m pytest -q'
)
NPM_LINT_CMD = "npm ci && npm run typecheck && npm run lint && npm test && npm run build"
PINNED_RUFF_CMD = RUFF_CMD.replace('ruff "$T/src"', 'ruff==0.17.6 "$T/src"')
PINNED_NPM_LINT_CMD = NPM_LINT_CMD.replace("npm ci", "npm ci && npm install --no-save oxlint@1.1.0")
RUFF_BLOCK = "Lint rules (ruff)\n- EXE001: a shebang in a file that is not executable; chmod 755 it or drop the shebang.\n"
LINT_BLOCK = "## Lint rules (lint)\n- oxlint default rule set.\n"


def run_cli(tmp_path, test_cmd, prompt=PROMPT):
    spec = SPEC.replace(f'TEST_CMD="{PYTEST}"', "TEST_CMD='" + test_cmd + "'")
    assert spec != SPEC or test_cmd == PYTEST
    folder = brief(tmp_path, spec, prompt)
    return subprocess.run([sys.executable, str(SCRIPT), str(folder)], capture_output=True, text=True)



def unpinned(linter):
    example = "for example oxlint@1.2.3 in TEST_CMD" if linter == "lint" else f"for example {linter}==1.2.3 in the install"
    return f"linter-unpinned: TEST_CMD runs {linter}, but does not pin it to an exact version ({example})"


def missing(linter):
    return (
        f'linter-rules-missing: TEST_CMD runs {linter}, but the prompt has no "Lint rules ({linter})"'
        " heading followed by at least one rule line"
    )


def test_ruff_without_rules_block_is_a_finding(tmp_path):
    result = run_cli(tmp_path, RUFF_CMD)
    assert result.returncode == 1
    assert result.stdout.splitlines() == [missing("ruff"), unpinned("ruff")]
    assert result.stderr == ""


def test_pinned_ruff_with_rules_block_is_clean(tmp_path):
    result = run_cli(tmp_path, PINNED_RUFF_CMD, PROMPT + "\n" + RUFF_BLOCK)
    assert result.returncode == 0
    assert result.stdout == ""
    assert result.stderr == ""


def test_unpinned_ruff_with_rules_block_is_unpinned_finding(tmp_path):
    result = run_cli(tmp_path, RUFF_CMD, PROMPT + "\n" + RUFF_BLOCK)
    assert result.returncode == 1
    assert result.stdout.splitlines() == [unpinned("ruff")]


def test_pinned_ruff_without_rules_block_is_rules_finding(tmp_path):
    result = run_cli(tmp_path, PINNED_RUFF_CMD)
    assert result.returncode == 1
    assert result.stdout.splitlines() == [missing("ruff")]


def test_no_linter_is_clean(tmp_path):
    result = run_cli(tmp_path, 'T=$(mktemp -d) && "$T/venv/bin/pip" install -q pytest ruff && "$T/venv/bin/python" -m pytest -q')
    assert result.returncode == 0
    assert result.stdout == ""


def test_two_linters_one_block_names_the_missing_one(tmp_path):
    cmd = PINNED_RUFF_CMD.replace('ruff==0.17.6 "$T/src"', 'ruff==0.17.6 mypy==1.13.0 "$T/src"')
    result = run_cli(tmp_path, cmd + " && \"$T/venv/bin/python\" -m mypy scripts", PROMPT + "\n" + RUFF_BLOCK)
    assert result.returncode == 1
    assert result.stdout.splitlines() == [missing("mypy")]


def test_npm_run_lint_without_block_is_a_finding(tmp_path):
    result = run_cli(tmp_path, NPM_LINT_CMD)
    assert result.returncode == 1
    assert result.stdout.splitlines() == [missing("lint"), unpinned("lint")]


def test_npm_run_lint_with_block_is_clean(tmp_path):
    result = run_cli(tmp_path, PINNED_NPM_LINT_CMD, PROMPT + "\n" + LINT_BLOCK)
    assert result.returncode == 0
    assert result.stdout == ""


@pytest.mark.parametrize("block", [
    "Lint rules (ruff)\n\n## Next section\n- EXE001\n",
    "Lint rules (ruff)\n```\n```\n",
    "The prompt has no Lint rules (ruff) block.\n- EXE001\n",
    "Lint rules (mypy)\n- no-untyped-defs\n",
])
def test_heading_without_its_own_rule_line_is_a_finding(tmp_path, block):
    result = run_cli(tmp_path, PINNED_RUFF_CMD, PROMPT + "\n" + block)
    assert result.stdout.splitlines() == [missing("ruff")]


@pytest.mark.parametrize("block", [
    "Lint rules (ruff):\nEXE001\n",
    "**Lint rules (Ruff)**\n- EXE001\n",
    "### Lint rules (ruff)\n```\nselect = default set\n```\n",
])
def test_heading_variants_count(tmp_path, block):
    result = run_cli(tmp_path, PINNED_RUFF_CMD, PROMPT + "\n" + block)
    assert result.stdout == ""


@pytest.mark.parametrize("cmd", [
    "pnpm lint",
    "yarn run lint",
    "npx eslint .",
    "swiftlint",
    "bunx biome check .",
    "ls; flake8",
    "if true; then pylint scripts; fi",
    "X=$(ruff check .)",
])
def test_each_listed_linter_is_detected(tmp_path, cmd):
    result = run_cli(tmp_path, cmd)
    assert result.returncode == 1
    lines = result.stdout.splitlines()
    assert len(lines) == 2
    assert lines[0].startswith("linter-rules-missing: TEST_CMD runs ")
    assert lines[1].startswith("linter-unpinned: TEST_CMD runs ")


@pytest.mark.parametrize("cmd", [
    "npm run lint-staged",
    "npm run typecheck",
    "cargo clippy --all-targets -- -D warnings",
    "grep -n ruff scripts/brief_lint.py",
])
def test_non_linter_commands_are_not_detected(tmp_path, cmd):
    result = run_cli(tmp_path, cmd)
    assert "linter-rules-missing" not in result.stdout
    assert "linter-unpinned" not in result.stdout


@pytest.mark.parametrize("cmd", [
    "$V/bin/pip install ruff==0.17.6 && ruff check .",
    "$V/bin/pip install 'ruff==0.17.6' && ruff check .",
    "$V/bin/uv pip install ruff==0.17.6 && uv run ruff check .",
    "npx eslint@9.15.0 .",
])
def test_exact_pins_pass(tmp_path, cmd):
    result = run_cli(tmp_path, cmd, PROMPT + "\nLint rules (ruff)\n- defaults\n\nLint rules (eslint)\n- defaults\n")
    assert "linter-unpinned" not in result.stdout


@pytest.mark.parametrize("cmd", [
    "$V/bin/pip install 'ruff>=0.17' && ruff check .",
    "$V/bin/pip install ruff==0.17.* && ruff check .",
    "$V/bin/pip install ruff~=0.17 && ruff check .",
    "npx eslint@latest .",
])
def test_inexact_pins_are_unpinned(tmp_path, cmd):
    result = run_cli(tmp_path, cmd, PROMPT + "\nLint rules (ruff)\n- defaults\n\nLint rules (eslint)\n- defaults\n")
    assert result.stdout.splitlines()[0].startswith("linter-unpinned: TEST_CMD runs ")
