---
name: verify-shuin
description: Verify shuin by running the real command against a throwaway ledger, the way the bridge does, and check the process-check output and exit codes. Use after any change to process-ran, process-check or the ledger, and before reporting a shuin change as verified.
---

# Verify shuin

Run the installed `shuin` command against a throwaway ledger. `init`, `process-ran` and `process-check` need no token and no network. Never point this at a real ledger.

If `shuin` is not on PATH, call the one in the virtualenv the package was installed into.

## 1. Make a throwaway ledger

```sh
export SHUIN_DB="$(mktemp -d)/ledger.db"
shuin init
```

`init` prints JSON with `db`, `token_file` and `id` (`"admin"`) and exits 0. The token file sits next to the ledger. Remove that folder when you finish.

## 2. Record one job the way the bridge does

The bridge records one row per step: waybook-warm-start, verify, scorecard (only on a bridge with the scorecard guard) and shuin-record. waybook-warm-start is accepted on process-ran but not required by process-check. Record the three required steps; recording waybook-warm-start is still valid. Here the verify step failed.

```sh
J=demo-job
shuin process-ran --job "$J" --step waybook-warm-start --status ok
shuin process-ran --job "$J" --step verify --status failed
shuin process-ran --job "$J" --step scorecard --status ok
shuin process-ran --job "$J" --step shuin-record --status ok
```

Each command prints nothing and exits 0.

## 3. Run the check

```sh
shuin process-check --since 1d; echo "exit=$?"
```

While SHU-04 is not merged, a failed verify step is not reported:

```
process-check: 1 jobs, 0 missing, 0 absent
exit=0
```

Once SHU-04 is merged the same commands print:

```
failed: demo-job verify failed
process-check: 1 jobs, 0 missing, 0 absent, 1 failed
exit=1
```

Use whichever block matches the code you are checking. If neither matches, the code or this file is wrong.

## 4. Control: a passing job

Repeat steps 1 to 3 in a new ledger with `--step verify --status passed`. Before and after SHU-04 the output is `process-check: 1 jobs, 0 missing, 0 absent` and the exit code is 0.

## 5. JSON

```sh
shuin process-check --since 1d --json; echo "exit=$?"
```

For the failed job, while SHU-04 is not merged:

```
{
  "since": "1d",
  "jobs": [
    "demo-job"
  ],
  "missing": [],
  "absent": [],
  "no_jobs": false
}
exit=0
```

Once SHU-04 is merged the object also has a `failed` list between `missing` and `absent`, and the exit code is 1.

## 6. Bad input

```sh
shuin process-ran --job demo-job --step waybook --status ok; echo "exit=$?"
```

The `shuin` command has empty stdout, stderr is `Process step is not usable.`, and its exit code is 1; no row is appended. The trailing `echo` prints `exit=1` to stdout and makes the combined shell command exit 0.

## Steps and statuses

Steps: shuin-record, verify, waybook-warm-start, scorecard. Statuses: ok, missing, error, not-run, passed, failed, timeout, none.

The bridge writes verify as passed, failed, timeout or none (none means the job had no TEST_CMD). It writes waybook-warm-start as ok, missing, error or not-run, shuin-record as ok or error, and scorecard as ok, none (no baseline), missing, error or not-run.

## Report

Give the exact stdout, stderr and exit code of every command you ran. A check you did not run is not verified.
