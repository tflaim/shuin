"""`shuin overlap --check`: run a repo's checks on heads that are merged together.

`a` renames a function and `b` adds a caller of the old name. Each passes alone
and they merge without a conflict, so only running the merge shows the break.
"""

import ast
import json
import os
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from shuin.cli import main
from shuin.errors import LedgerError
from shuin.mcp import call_tool
from tests.conftest import open_card, snap

ROOT = Path(__file__).resolve().parents[1]
CHECK = f"{shlex.quote(sys.executable)} check.py"
BASE = {"lib.py": "def old():\n    return 2\n", "check.py": "import lib\n"}
RENAME = {"lib.py": "def new():\n    return 2\n"}
CALLER = {"check.py": "import lib\nassert lib.old() == 2\n"}


def _git(repo, *args):
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr or proc.stdout
    return proc.stdout.strip()


def _commit(repo, files, message):
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    path = tmp_path / "live"
    path.mkdir()
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.email", "dev@example.com")
    _git(path, "config", "user.name", "Dev")
    _git(path, "remote", "add", "origin", "https://github.com/acme/app.git")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr("tempfile.tempdir", str(scratch))
    monkeypatch.setenv("TMPDIR", str(scratch))
    yield path
    assert list(scratch.iterdir()) == [], "clones were left behind"


def _heads(repo, base, **branches):
    _commit(repo, base, "base")
    for name, files in branches.items():
        _git(repo, "checkout", "-b", name)
        _commit(repo, {f"{name}.txt": name, **files}, name)
        _git(repo, "checkout", "main")


def _overlap(env, capsys, repo, *args):
    code = main(["--db", str(env.db), "--token", env.tokens["eng-lead"], "--json", "overlap", "--repo", str(repo), *args])
    return code, json.loads(capsys.readouterr().out)


def _ab(env, capsys, repo, *checks, extra=()):
    args = [item for check in checks or (CHECK,) for item in ("--check", check)]
    return _overlap(env, capsys, repo, "--branch", "a", "--branch", "b", *args, *extra)


def test_a_break_that_only_the_merge_has_is_a_collision(env, repo, capsys):
    _heads(repo, BASE, a=RENAME, b=CALLER)
    evidence = env.ledger.conn.execute("SELECT COUNT(*) FROM evidence").fetchone()[0]
    before = sorted(item.name for item in (repo / ".git").iterdir())
    code, body = _ab(env, capsys, repo)
    assert code == 1
    result = body["merge_check"]
    assert result["status"] == "collision"
    assert result["heads"] == [
        {"base": "main", "sha": _git(repo, "rev-parse", "main")},
        {"branch": "a", "sha": _git(repo, "rev-parse", "a")},
        {"branch": "b", "sha": _git(repo, "rev-parse", "b")},
    ]
    assert result["failures"][0]["on"] == "the merge"
    assert "has no attribute 'old'" in result["failures"][0]["output"]
    assert [item["check"] for item in body["findings"]] == ["merge_check"]
    assert "_keys" not in body["findings"][0]
    # A result about several heads must never stand in for one PR's own run.
    assert env.ledger.conn.execute("SELECT COUNT(*) FROM evidence").fetchone()[0] == evidence
    assert sorted(item.name for item in (repo / ".git").iterdir()) == before
    assert _git(repo, "status", "--porcelain") == ""


def test_compatible_branches_pass(env, repo, capsys):
    _heads(repo, BASE, a=RENAME, b={"other.py": "x = 1\n"})
    code, body = _ab(env, capsys, repo)
    assert (code, body["merge_check"]["status"], body["findings"]) == (0, "passed", [])


def test_one_branch_is_checked_against_a_base_that_moved(env, repo, capsys):
    _heads(repo, BASE, b=CALLER)
    _commit(repo, RENAME, "main moves")
    code, body = _overlap(env, capsys, repo, "--branch", "b", "--check", CHECK)
    assert (code, body["merge_check"]["status"]) == (1, "collision")


def test_a_branch_that_already_fails_is_not_called_a_collision(env, repo, capsys):
    _heads(repo, BASE, a={"check.py": "raise SystemExit('broken alone')\n"}, b={})
    code, body = _ab(env, capsys, repo)
    assert (code, body["merge_check"]["status"], body["findings"]) == (1, "not_checked", [])
    assert body["merge_check"]["reason"] == "Checks already fail before any merge on a."
    assert body["merge_check"]["failures"][0]["on"] == "a"
    assert "broken alone" in body["merge_check"]["failures"][0]["output"]


def test_a_text_conflict_is_not_checked(env, repo, capsys):
    _heads(repo, BASE, a={"lib.py": "def old():\n    return 3\n"}, b={"lib.py": "def old():\n    return 4\n"})
    code, body = _ab(env, capsys, repo)
    assert (code, body["merge_check"]["status"]) == (1, "not_checked")
    assert body["merge_check"]["reason"] == "Merging b has a text conflict."


def test_a_crash_only_in_the_merge_is_a_collision(env, repo, capsys):
    crash = "import os\nif os.path.exists('a.txt') and os.path.exists('b.txt'):\n    os.abort()\n"
    _heads(repo, {"check.py": crash}, a={}, b={})
    code, body = _ab(env, capsys, repo)
    assert (code, body["merge_check"]["status"]) == (1, "collision")
    assert body["merge_check"]["failures"][0]["exit"] == -signal.SIGABRT


def test_a_card_is_checked_at_its_recorded_head(env, repo, capsys):
    _heads(repo, BASE, a=RENAME, b=CALLER)
    head = _git(repo, "rev-parse", "a")
    card = open_card(env, number=5, node="PR_node_5", title="rename")
    env.ledger.apply_github_snapshot(snap(number=5, node="PR_node_5", branch="a", head=head))
    _git(repo, "branch", "-f", "a", "main")
    code, body = _overlap(env, capsys, repo, card["id"], "--branch", "b", "--check", CHECK)
    assert (code, body["merge_check"]["status"]) == (1, "collision")
    assert {"task_id": card["id"], "repo": "acme/app", "pr": 5, "sha": head} in body["merge_check"]["heads"]
    env.ledger.apply_github_snapshot(snap(number=5, node="PR_node_5", branch="a", head="d" * 40))
    code, body = _overlap(env, capsys, repo, card["id"], "--branch", "b", "--check", CHECK)
    assert (code, body["merge_check"]["status"]) == (1, "not_checked")
    assert "acme/app#5 is not in the checkout" in body["merge_check"]["reason"]


def test_an_editable_install_of_the_live_checkout_is_not_what_gets_tested(env, repo, tmp_path, capsys):
    venv = tmp_path / "venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True)
    site = next(venv.glob("lib/python*/site-packages"))
    (site / "app.pth").write_text(f"{repo / 'src'}\n", encoding="utf-8")
    base = {"src/app/__init__.py": "", "src/app/lib.py": BASE["lib.py"], "tests/check.py": "import app.lib\n"}
    _heads(repo, base, a={"src/app/lib.py": RENAME["lib.py"]}, b={"tests/check.py": "from app.lib import old\n"})
    code, body = _ab(env, capsys, repo, f"{shlex.quote(str(venv / 'bin' / 'python'))} tests/check.py")
    assert (code, body["merge_check"]["status"]) == (1, "collision"), body["merge_check"]


def test_a_command_cannot_name_tracked_files_in_a_live_worktree(env, repo, capsys):
    _heads(repo, {**BASE, ".gitignore": ".venv\n"}, a=RENAME, b=CALLER)
    code, body = _ab(env, capsys, repo, f"{shlex.quote(sys.executable)} {shlex.quote(str(repo / 'check.py'))}")
    assert (code, body["error"]) == (1, "bad_check")
    (repo / ".venv").mkdir()
    tool = repo / ".venv" / "tool"
    tool.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} check.py\n", encoding="utf-8")
    tool.chmod(0o755)
    code, body = _ab(env, capsys, repo, shlex.quote(str(tool)))
    assert (code, body["merge_check"]["status"]) == (1, "collision")


def test_checks_get_git_metadata_but_not_the_ledger_token(env, repo, capsys, monkeypatch):
    monkeypatch.setenv("SHUIN_TOKEN", "secret")
    monkeypatch.setenv("SHUIN_DB", str(env.db))
    probe = (
        "import os, subprocess\n"
        "assert not [key for key in os.environ if key.startswith(('SHUIN_', 'GIT_'))]\n"
        "top = subprocess.check_output(['git', 'rev-parse', '--show-toplevel'], text=True).strip()\n"
        "assert os.path.realpath(top) == os.path.realpath(os.getcwd())\n"
        "subprocess.check_call(['git', 'rev-parse', '--verify', 'HEAD'])\n"
    )
    _heads(repo, {"check.py": probe}, a={}, b={})
    monkeypatch.setenv("GIT_WORK_TREE", str(repo))
    code, body = _ab(env, capsys, repo)
    monkeypatch.delenv("GIT_WORK_TREE")
    assert (code, body["merge_check"]["status"]) == (0, "passed"), body["merge_check"]


def test_clones_use_the_attributes_of_the_commit_being_checked(env, repo, capsys):
    base = {".gitattributes": "*.dat text eol=lf\n", "f.dat": "x\ny\n", "check.py": ""}
    strict = {"check.py": "assert b'\\r' not in open('f.dat', 'rb').read()\n"}
    _heads(repo, base, a={".gitattributes": "*.dat text eol=crlf\n"}, b=strict)
    code, body = _ab(env, capsys, repo)
    assert (code, body["merge_check"]["status"]) == (1, "collision")


def test_the_merge_follows_the_repos_merge_attributes(env, repo, capsys):
    base = {".gitattributes": "log.txt merge=union\n", "log.txt": "start\n", "check.py": ""}
    _heads(repo, base, a={"log.txt": "start\nfrom a\n"}, b={"log.txt": "start\nfrom b\n"})
    code, body = _ab(env, capsys, repo)
    assert (code, body["merge_check"]["status"]) == (0, "passed"), body["merge_check"]


def test_every_clone_has_the_same_directory_name(env, repo, tmp_path, capsys):
    names = tmp_path / "names"
    _heads(repo, {"check.py": f"import os\nopen({str(names)!r}, 'a').write(os.path.basename(os.getcwd()) + '\\n')\n"}, a={}, b={})
    code, _body = _ab(env, capsys, repo)
    assert code == 0
    assert names.read_text(encoding="utf-8").split() == ["repo"] * 4


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _gone(pid):
    for _ in range(100):
        if not _alive(pid):
            return True
        time.sleep(0.05)
    return False


def test_a_process_left_by_a_check_is_stopped(env, repo, tmp_path, capsys):
    pids = tmp_path / "pids"
    leave = f"import subprocess\nchild = subprocess.Popen(['sleep', '30'])\nopen({str(pids)!r}, 'a').write(f'{{child.pid}}\\n')\n"
    _heads(repo, {"check.py": leave}, a={}, b={})
    code, body = _ab(env, capsys, repo)
    assert (code, body["merge_check"]["status"]) == (0, "passed")
    found = [int(line) for line in pids.read_text(encoding="utf-8").split()]
    assert len(found) == 4 and all(_gone(pid) for pid in found)


def test_a_timeout_is_not_checked(env, repo, capsys):
    _heads(repo, {"check.py": "import time\ntime.sleep(30)\n"}, a={}, b={})
    started = time.monotonic()
    code, body = _ab(env, capsys, repo, extra=("--check-timeout", "0.5"))
    assert (code, body["merge_check"]["status"]) == (1, "not_checked")
    assert "timed out after 0.5 seconds" in body["merge_check"]["reason"]
    assert time.monotonic() - started < 15


def test_a_read_only_directory_does_not_lose_the_answer(env, repo, capsys):
    _heads(repo, {"check.py": "import os\nos.mkdir('cache')\nopen('cache/f', 'w').close()\nos.chmod('cache', 0o555)\n"}, a={}, b={})
    code, body = _ab(env, capsys, repo)
    assert (code, body["merge_check"]["status"]) == (0, "passed")


def test_a_temp_directory_inside_a_project_is_refused(env, repo, tmp_path, capsys, monkeypatch):
    _heads(repo, BASE, a=RENAME, b=CALLER)
    inside = tmp_path / "project" / "tmp"
    inside.mkdir(parents=True)
    (tmp_path / "project" / "pyproject.toml").write_text("", encoding="utf-8")
    monkeypatch.setattr("tempfile.tempdir", str(inside))
    code, body = _ab(env, capsys, repo)
    assert (code, body["merge_check"]["status"]) == (1, "not_checked")
    assert "inside a project" in body["merge_check"]["reason"]


def test_sigterm_stops_the_check_and_removes_the_clones(env, repo, tmp_path):
    pidfile = tmp_path / "pid"
    _heads(repo, {"check.py": f"import os, time\nopen({str(pidfile)!r}, 'w').write(str(os.getpid()))\ntime.sleep(30)\n"}, a={}, b={})
    proc = subprocess.Popen(
        [sys.executable, "-m", "shuin", "--db", str(env.db), "--token", env.tokens["eng-lead"], "overlap", "--repo", str(repo)]
        + ["--branch", "a", "--check", CHECK],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(200):
            if pidfile.exists() and pidfile.read_text(encoding="utf-8"):
                break
            time.sleep(0.05)
        proc.terminate()
        assert proc.wait(timeout=15) == 128 + signal.SIGTERM
    finally:
        if proc.poll() is None:
            proc.kill()
    assert _gone(int(pidfile.read_text(encoding="utf-8")))


def test_only_the_cli_flag_runs_commands(env, repo, tmp_path, capsys):
    ran = tmp_path / "ran"
    _heads(repo, {"check.py": f"open({str(ran)!r}, 'w').close()\n"}, a={}, b={})
    code, body = _overlap(env, capsys, repo, "--branch", "a", "--branch", "b")
    assert code == 0
    assert set(body) == {"task_id", "overlaps", "hunks", "findings", "notes"}
    card = open_card(env)
    env.ledger.set_setting("overlap.checkout", str(repo))
    body = call_tool(env.ledger, env.actors["eng-lead"], "check_overlap", {"task_id": card["id"], "check": [CHECK], "merge_commands": [CHECK]})
    assert "merge_check" not in json.dumps(body, default=str)
    assert not ran.exists()


@pytest.mark.parametrize("command", ["", "'unbalanced"])
def test_a_check_needs_a_usable_command(env, repo, command):
    _heads(repo, BASE, a=RENAME)
    with pytest.raises(LedgerError) as caught:
        env.ledger.check_overlap(env.actors["eng-lead"], branches=["a"], repo_path=repo, merge_commands=[command])
    assert caught.value.code == "bad_check"


def test_windows_overlap_check_is_not_a_job_error(repo, monkeypatch):
    from shuin.merge_check import MergeCheck

    _heads(repo, BASE, a=RENAME, b=CALLER)
    monkeypatch.setattr(os, "name", "nt")
    with pytest.raises(LedgerError) as caught:
        MergeCheck(repo, [CHECK], focus={"branch:a", "branch:b"})
    assert caught.value.code == "check_unsupported"
    assert "overlap --check" in caught.value.message
    assert "job" not in caught.value.message.lower()


def test_merge_check_does_not_import_jobs():
    tree = ast.parse((ROOT / "shuin" / "merge_check.py").read_text(encoding="utf-8"))
    imported = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "shuin.jobs":
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names if alias.name == "shuin.jobs" or alias.name.startswith("shuin.jobs."))
    assert imported == []
