"""Run a repo's own checks on named branches merged together.

Two branches can each pass and merge without a conflict, and still break each
other: one renames a function, the other adds a caller of the old name. This
check merges the base and the named subjects in a throwaway clone and runs the
caller's commands there. It is an ordinary ``overlap`` check, but it is not in
``default_registry``: it executes code from those branches, so only the CLI's
``--check`` turns it on. HTTP and MCP cannot.

The answer is ``passed``, ``collision``, or ``not_checked``. A collision means
that every commit passed alone and the merge did not. Anything short of a full
answer is ``not_checked`` with a reason. It is never reported as a pass.

Every commit gets its own clone in the system temp directory, outside the
repo, so a tool that looks in parent directories cannot find a live worktree.
Ignored files are not copied. A repo that needs ``node_modules`` installs it as
its first check. A virtualenv elsewhere can be named by path; ``PYTHONPATH``
puts the clone ahead of an editable install that points at a live checkout.

Nothing is written to the ledger. The result covers several heads, and an
evidence row covers one, so a stored result would outlive a moved sibling.
"""

import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from shuin.errors import LedgerError
from shuin.jobs import _kill_group
from shuin.overlap import Check, Subject, checkout_remote, default_base

DEFAULT_TIMEOUT = 600
_OUTPUT_CAP = 64 * 1024 * 1024
_TAIL = 2000
# A tool that finds one of these above the clone would read the wrong project.
_MARKERS = (
    ".git",
    "package.json",
    "tsconfig.json",
    "node_modules",
    "pyproject.toml",
    "pytest.ini",
    "setup.cfg",
    "tox.ini",
)
# Settings in the repo's own config that change how files are written or merged.
_CONTENT_CONFIG = r"^(filter\..*|merge\..*\.driver|core\.(autocrlf|eol))$"
# A crash is a result. Any other signal came from outside the check.
_CRASHES = {signal.SIGABRT, signal.SIGBUS, signal.SIGFPE, signal.SIGILL, signal.SIGSEGV, signal.SIGTRAP}


class _NotChecked(Exception):
    pass


def _require_posix() -> None:
    if os.name == "nt" or not hasattr(os, "fork") or not hasattr(os, "setsid") or not hasattr(os, "killpg"):
        raise LedgerError(
            400,
            "check_unsupported",
            "shuin overlap --check needs a POSIX system. Windows is not supported.",
        )


class MergeCheck(Check):
    name = "merge_check"

    def __init__(self, repo: Path, commands: list[str], *, focus: set[str], base=None, timeout=None):
        _require_posix()
        self._repo = Path(repo)
        self._live = _worktrees(self._repo)
        self._commands = [(text, _argv(text, self._live)) for text in commands]
        self._focus = focus
        self._base = base or default_base(self._repo)
        self._timeout = DEFAULT_TIMEOUT if timeout is None else timeout
        if self._timeout <= 0:
            raise LedgerError(400, "bad_timeout", "A check timeout must be more than zero seconds.")
        self.report = {
            "status": "not_checked",
            "reason": None,
            "commands": list(commands),
            "heads": [],
            "failures": [],
        }

    def run(self, subjects: list[Subject]) -> list[dict]:
        chosen = [subject for subject in subjects if subject.key in self._focus]
        try:
            with _exit_on_signal():
                self._check(chosen)
        except _NotChecked as exc:
            self.report["reason"] = str(exc)
        if self.report["status"] != "collision":
            return []
        return [
            {
                "check": self.name,
                "severity": "error",
                "message": "checks pass on each head alone and fail once merged",
                "heads": self.report["heads"],
                "commands": [item["command"] for item in self.report["failures"]],
                "_keys": sorted(subject.key for subject in chosen),
            }
        ]

    def _check(self, subjects: list[Subject]) -> None:
        heads = self._heads(subjects)
        self.report["heads"] = [{**party, "sha": sha} for _label, party, sha in heads]
        temp = Path(tempfile.gettempdir()).resolve()
        for parent in (temp, *temp.parents):
            for marker in _MARKERS:
                if (parent / marker).exists():
                    raise _NotChecked(
                        f"The temp directory is inside a project: {parent / marker} exists. Set TMPDIR to another directory."
                    )
        scratch = Path(tempfile.mkdtemp(prefix="shuin-merge-", dir=temp))
        try:
            self._judge(scratch, heads)
        finally:
            _remove(scratch)

    def _judge(self, scratch: Path, heads) -> None:
        source = Path(self._git(self._repo, "rev-parse", "--path-format=absolute", "--git-common-dir").strip())
        config = self._content_config()
        checked = set()
        broken = []
        for label, _party, sha in heads:
            if sha in checked:
                continue
            checked.add(sha)
            failures = self._run_checks(self._clone(scratch, source, sha, config), label)
            self.report["failures"].extend(failures)
            if failures:
                broken.append(label)
        if broken:
            raise _NotChecked(f"Checks already fail before any merge on {', '.join(broken)}.")
        merges = self._clone(scratch, source, None, config)
        merged = heads[0][2]
        for label, _party, sha in heads[1:]:
            merged = self._merge(merges, merged, sha, label)
        failures = self._run_checks(self._clone(scratch, merges / ".git", merged, config), "the merge")
        self.report["failures"] = failures
        self.report["status"] = "collision" if failures else "passed"

    def _heads(self, subjects: list[Subject]) -> list[tuple[str, dict, str]]:
        """The base, then each named subject, each pinned to a commit in this checkout."""
        remote = checkout_remote(self._repo)
        heads = [(self._base, {"base": self._base}, self._commit(self._base, self._base))]
        for subject in subjects:
            if subject.kind == "pr":
                label = f"{subject.repo}#{subject.pr}"
                party = {"task_id": subject.task_id, "repo": subject.repo, "pr": subject.pr}
                if subject.repo != remote:
                    raise _NotChecked(f"{label} does not belong to this checkout's origin.")
                # Only the recorded head. The local branch of that name may be older.
                ref = subject.sha
                if not ref:
                    raise _NotChecked(f"{label} has no recorded head. Run shuin poll.")
            elif subject.kind == "branch":
                label = ref = subject.branch
                party = {"branch": subject.branch}
            else:
                label = ref = subject.sha
                party = {"ref": subject.sha}
            heads.append((label, party, self._commit(ref, label)))
        if len(heads) < 2:
            raise _NotChecked("No open PR, branch, or commit was named.")
        return heads

    def _commit(self, ref: str, label: str) -> str:
        code, out, _err = self._try_git(self._repo, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{ref}^{{commit}}")
        if code != 0:
            raise _NotChecked(f"The head of {label} is not in the checkout. Fetch it first.")
        return out.strip()

    def _content_config(self) -> list[str]:
        code, out, _err = self._try_git(self._repo, "config", "--local", "-z", "--get-regexp", _CONTENT_CONFIG)
        if code != 0:
            return []
        args = []
        for entry in filter(None, out.split("\0")):
            args += ["-c", entry.replace("\n", "=", 1)]
        return args

    def _clone(self, scratch: Path, source: Path, sha: str | None, config: list[str]) -> Path:
        # Every clone has the same directory name, so a path filter treats them alike.
        target = Path(tempfile.mkdtemp(dir=scratch)) / "repo"
        self._git(scratch, "clone", "--quiet", "--shared", "--no-checkout", "--template=", *config, str(source), str(target))
        if sha:
            self._git(target, "-c", "core.hooksPath=/dev/null", "checkout", "--quiet", "--detach", sha)
        return target

    def _merge(self, clone: Path, ours: str, theirs: str, label: str) -> str:
        """Merge without a working tree. Attributes come from the commit being merged into."""
        code, out, err = self._try_git(clone, f"--attr-source={ours}", "merge-tree", "--write-tree", ours, theirs)
        tree = out.split("\n", 1)[0].strip()
        if code == 1 and re.fullmatch(r"[0-9a-f]{40,64}", tree):
            raise _NotChecked(f"Merging {label} has a text conflict.")
        if code != 0:
            raise _NotChecked(f"Merging {label} failed: {_tail(err)}")
        return self._git(clone, "commit-tree", tree, "-p", ours, "-p", theirs, "-m", f"Merge {label}").strip()

    def _run_checks(self, clone: Path, label: str) -> list[dict]:
        failures = []
        log = clone.parent / "output.log"
        for text, argv in self._commands:
            code = self._execute(argv, clone, log, f"`{text}` on {label}")
            if code != 0:
                output = _tail(log.read_bytes()[-4 * _TAIL :].decode("utf-8", "replace"))
                failures.append({"command": text, "on": label, "exit": code, "output": output})
        return failures

    def _execute(self, argv: list[str], clone: Path, log: Path, what: str) -> int:
        with log.open("wb") as out:
            try:
                proc = subprocess.Popen(
                    argv,
                    cwd=clone,
                    env=_check_env(clone, self._live),
                    stdin=subprocess.DEVNULL,
                    stdout=out,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            except OSError as exc:
                raise _NotChecked(f"{what} did not start: {exc.strerror or exc}.") from exc
        grace = 2.0
        deadline = time.monotonic() + self._timeout
        try:
            while True:
                try:
                    code = proc.wait(timeout=0.1)
                    break
                except subprocess.TimeoutExpired:
                    if time.monotonic() > deadline:
                        raise _NotChecked(f"{what} timed out after {self._timeout:g} seconds.") from None
                    if log.stat().st_size > _OUTPUT_CAP:
                        raise _NotChecked(f"{what} wrote more than {_OUTPUT_CAP // 1024 // 1024} MB.") from None
            grace = 0.0
        finally:
            # A server left by one clone must not answer for the next one.
            _kill_group(proc.pid, grace)
            proc.wait()
        if code < 0 and -code not in _CRASHES:
            raise _NotChecked(f"{what} was killed by signal {-code}.")
        return code

    def _git(self, cwd: Path, *args: str) -> str:
        code, out, err = self._try_git(cwd, *args)
        if code != 0:
            raise _NotChecked(f"git {args[0]} failed: {_tail(err)}")
        return out

    def _try_git(self, cwd: Path, *args: str) -> tuple[int, str, str]:
        try:
            return _git(cwd, args, self._timeout)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise _NotChecked(f"git {args[0]} did not finish.") from exc


def _git(cwd: Path, args, timeout: float) -> tuple[int, str, str]:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(
        GIT_TERMINAL_PROMPT="0",
        GIT_OPTIONAL_LOCKS="0",
        GIT_AUTHOR_NAME="Shuin",
        GIT_AUTHOR_EMAIL="shuin@localhost",
        GIT_COMMITTER_NAME="Shuin",
        GIT_COMMITTER_EMAIL="shuin@localhost",
    )
    proc = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, timeout=timeout, env=env, check=False)
    return proc.returncode, proc.stdout.decode("utf-8", "replace"), proc.stderr.decode("utf-8", "replace")


def _worktrees(repo: Path) -> list[Path]:
    try:
        code, out, _err = _git(repo, ["worktree", "list", "--porcelain", "-z"], 30)
    except (OSError, subprocess.TimeoutExpired):
        code, out = 1, ""
    found = [Path(line[len("worktree ") :]).resolve() for line in out.split("\0") if line.startswith("worktree ")]
    if code != 0 or not found:
        raise LedgerError(400, "not_a_repo", "Overlap needs a git checkout.")
    return found


def _owner(path: str, live: list[Path]) -> Path | None:
    if not os.path.isabs(path):
        return None
    real = Path(path).resolve()
    # The deepest match, because a worktree can sit inside another one.
    owners = [root for root in live if real == root or root in real.parents]
    return max(owners, key=lambda root: len(root.parts), default=None)


def _argv(text: str, live: list[Path]) -> list[str]:
    try:
        argv = shlex.split(text)
    except ValueError as exc:
        raise LedgerError(400, "bad_check", "A check has unbalanced quotes.") from exc
    if not argv:
        raise LedgerError(400, "bad_check", "A check needs a command.")
    for arg in argv:
        path = arg.partition("=")[2] if arg.startswith("-") and "=" in arg else arg
        root = _owner(path, live)
        if root is None:
            continue
        # An ignored path, such as a virtualenv, is fine. A tracked one is the live code.
        # The spelling is kept: resolving a virtualenv's python would leave the virtualenv.
        relative = os.path.relpath(os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path)), root)
        code, out, _err = _git(root, ["ls-files", "--", relative], 30)
        if code != 0 or out.strip():
            raise LedgerError(400, "bad_check", f"{path} is in a live worktree. Use a path relative to the repo.")
    return argv


def _check_env(clone: Path, live: list[Path]) -> dict[str, str]:
    """The caller's environment without what would point a check at other code or at the ledger."""
    source = os.environ
    under_npm = bool(source.get("npm_command") or source.get("npm_lifecycle_event"))
    env = {}
    for key, value in source.items():
        if key.startswith(("GIT_", "SHUIN_", "PYTEST_XDIST_")):
            continue
        if key in ("LEDGER_TOKEN", "NODE_TEST_CONTEXT", "PYTEST_CURRENT_TEST"):
            continue
        if under_npm and (key.lower().startswith("npm_") or key == "INIT_CWD"):
            continue
        env[key] = value
    paths = [str(clone)]
    if (clone / "src").is_dir():
        paths.append(str(clone / "src"))
    paths += [item for item in env.get("PYTHONPATH", "").split(os.pathsep) if item and _owner(item, live) is None]
    env["PYTHONPATH"] = os.pathsep.join(paths)
    env["PWD"] = str(clone)
    return env


def _tail(text: str) -> str:
    text = text.strip()
    return text if len(text) <= _TAIL else "..." + text[-_TAIL:]


def _remove(path: Path) -> None:
    """Delete a tree, including one where a check left read-only directories."""
    shutil.rmtree(path, ignore_errors=True)
    if not path.exists():
        return
    for root, dirs, _files in os.walk(path):
        for name in [root, *(os.path.join(root, item) for item in dirs)]:
            if not os.path.islink(name):
                try:
                    os.chmod(name, stat.S_IRWXU)
                except OSError:
                    pass
    shutil.rmtree(path, ignore_errors=True)


@contextmanager
def _exit_on_signal():
    """Turn SIGTERM and SIGHUP into an exception, so the clones and the check are cleaned up."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def leave(signum, _frame):
        raise SystemExit(128 + signum)

    before = {signum: signal.signal(signum, leave) for signum in (signal.SIGTERM, signal.SIGHUP)}
    try:
        yield
    finally:
        for signum, handler in before.items():
            signal.signal(signum, handler)
