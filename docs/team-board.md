# Team board

`team_board.py` refreshes a Markdown view of open GitHub issues and pull requests, with optional local Gauntlet verdicts. It reads GitHub through `gh` and never changes labels or issues. Python 3.11+, the standard library, and an authenticated `gh` are sufficient.

```text
python3 scripts/team_board.py --repos <owner/name,owner/name,...> --out <path> [--verdicts <path>] [--now <YYYY-MM-DDTHH:MM:SSZ>]
```

`--now` fixes the generated timestamp for reproducible output; by default the script uses the current UTC time.

The onbox invocation is:

```text
python3 scripts/team_board.py --repos tflaim/cosa,tflaim/shuin,tflaim/swipe-or,tflaim/fuda,tflaim/waybook,tflaim/skills,tflaim/sordino,tflaim/temper,tflaim/recipe-lab --verdicts <ledger path> --out <board path>
```

The ledger is `/workspace/gauntlet-verdicts.jsonl`; the board file lives under `/workspace`. Substitute the actual paths for the placeholders. Creating the five stage labels in each repository is a separate manual step.

The board starts with `<!-- team-board schema=1 -->`. Its header records `schema: team-board/1`, `generated_at`, sorted `repos`, `verdicts` with `skipped`, and `open` totals split into issues and PRs. Counts has stage, issues, and prs columns; drafts count as PRs. A schema change is required when columns change; consumers should refuse unknown schemas.

Items columns: repo, kind, number, stage, verdict, head, verdict_sha, updated_at, labels, title, url

`kind` is issue, pr, or draft. `repo` is the owner/name repository; `number` is the GitHub number. `stage` is the label-derived stage; `verdict` is the selected ledger result. `head` shows the current PR head’s first eight SHA characters; `verdict_sha` shows the selected verdict head’s first eight characters; issues use `-` for both, and a missing selected verdict uses `-` for `verdict_sha`. `updated_at` comes from GitHub. `labels` lists alphabetically sorted names separated by commas, or `-` when empty. `title` is the GitHub item title. Labels and titles replace each pipe with `\|` and each carriage return or newline with a space. `url` links to the item.

The recognized labels are `stage:needs-thomas`, `stage:blocked`, `stage:verifying`, `stage:building`, and `stage:brief`, in that order. No recognized label means unstaged; multiple recognized labels mean conflict. Unknown labels such as `stage:bogus` remain visible but do not set a stage. Conflict and unstaged follow the five stages. Within a stage, rows sort by repository and number.

Verdicts join by repository and PR number. The newest verdict matching the current head wins, even when an older-head verdict has a later timestamp. Otherwise the newest older-head verdict appears as `stale:PASS`, for example. Timestamp comparisons use instants across timezone offsets; later lines break ties. PASS, FAIL, BLOCKED, and other uppercase verdict tokens are retained as written. `none` means no usable verdict, `n/a` means no ledger was requested, and `-` applies to issues.

The JSONL reader uses `event`, `ts`, `repo`, `pr`, `pr_url`, `head`, and `verdict`; other fields, including `job`, are ignored. `event` must be verdict. A GitHub pull URL can supply the repository and PR number; numeric PR strings are accepted. Verdict rows need a valid timestamp with UTC or a timezone offset, repository/positive PR number, 40-character lowercase hexadecimal head, and uppercase verdict token. Invalid JSON, nonobjects, and malformed verdict records increase skipped; other event records are ignored. The ledger is read before GitHub requests. A missing or unreadable requested ledger fails the refresh and marks the board stale.

Requests use only `gh api -X GET`, with a 60-second timeout per command. Both issues and pulls paginate in pages of 100, with a maximum of 20 pages per endpoint. PR entries from the issues endpoint are excluded. Sorting makes repeated runs deterministic when inputs and `--now` are unchanged.

Exit 0 means the board was written. Exit 1 means refresh failed: the previous content is retained beneath a stale banner if the destination is writable. If it cannot be written, the existing file remains unchanged and stderr reports the write failure. Exit 2 means invalid CLI usage, with no output changes or GitHub calls.

A failed refresh writes this banner before the previous content:

```text
<!-- team-board stale -->
> STALE: refresh failed at <time>: <error>
> <note>
<!-- /team-board stale -->
```

The note depends on the retained content: a schema-marked board uses its generated timestamp, other nonempty text is treated as an earlier handwritten file, and absent or empty content means no earlier board exists. The note is one of:

- `The board below is from the last successful run (generated_at <time>).`
- `The text below is an earlier file, not a board written by this script.`
- `No earlier board exists.`

A later failure replaces the banner instead of stacking it. A successful refresh removes it. Writes replace the destination atomically and leave no temporary files behind.
