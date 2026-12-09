Shuin is a local-first ledger for a lead and a human to coordinate coding agents. It uses Python 3.11 or newer and has no runtime dependencies. [README.md](README.md) covers usage; [CONTRIBUTING.md](CONTRIBUTING.md) is for people; this file is for agents.

## Setup

Create a virtualenv outside the repository, then install from the repository root:

```sh
python3 -m venv /tmp/shuin-venv
/tmp/shuin-venv/bin/pip install -e '.[dev]'
```

Hook tests require `git`, `awk`, `mktemp`, `sed`, and `perl`.

## Verify

From the repository root, run `PYTHON=/tmp/shuin-venv/bin/python sh scripts/verify.sh` (substitute your virtualenv's Python). It runs pytest and the hook tests, writes `verify.json`, and prints its path. Exit 0 means both suites passed. Keep `scripts/verify.sh` unchanged.

After changing `process-ran`, `process-check`, or the ledger, follow [skills/verify-shuin/SKILL.md](skills/verify-shuin/SKILL.md) against a throwaway ledger.

## Code rules

Match the surrounding code; no formatter or linter is configured. Make the smallest diff that solves the task. Keep runtime dependencies empty. Tests assert what a user or caller observes, not how code is arranged. Do not weaken a test to get green.

## Commits and pushes

Bridge jobs never commit or push; the bridge commits the changes. Outside bridge jobs, enable the maintainer's hooks once per clone with `git config core.hooksPath githooks`.

Hooks reject messages rather than editing them. `commit-msg` exits 1 if author or committer differs from `Thomas Flaim <tflaim@gmail.com>`, or if AI attribution is present. Never include a `Co-authored-by`, `Generated-by`, or `Made-with` line, whatever its value. See [CONTRIBUTING.md](CONTRIBUTING.md#house-commit-message-rules-opt-in) for the full attribution policy.

`pre-push` rechecks every unpushed commit and annotated tag message using the same identity and attribution rules, catching commits made with `--no-verify`. It refuses pushes to `main`, `master`, and branches outside `tflaim/<slug>`. Fix rejected messages by deleting the offending lines and amending or rewording the commit.

## Boundaries

The hooks are handwritten maintainer policy; keep them unchanged in a bridge job. Keep README.md and CONTRIBUTING.md unchanged.

Follow [SECURITY.md](SECURITY.md) and report security problems privately, never in a public issue or pull request. Keep SECURITY.md unchanged. Never commit secrets, tokens, or the `owner.token` file that `shuin init` writes next to the ledger.
