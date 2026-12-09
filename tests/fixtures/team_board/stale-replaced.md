<!-- team-board stale -->
> STALE: refresh failed at 2026-12-09T04:00:00Z: gh api repos/tflaim/shuin/issues?state=open&per_page=100&page=1: gh: Not Found (HTTP 404)
> The board below is from the last successful run (generated_at 2026-12-08T22:30:00Z).
<!-- /team-board stale -->
<!-- team-board schema=1 -->
# Team board
schema: team-board/1
generated_at: 2026-12-08T22:30:00Z
repos: tflaim/shuin tflaim/waybook
verdicts: verdicts.jsonl skipped=3
open: 8 (issues 3, prs 5)

## Counts
| stage | issues | prs |
|---|---|---|
| needs-thomas | 0 | 1 |
| blocked | 0 | 1 |
| verifying | 0 | 1 |
| building | 0 | 0 |
| brief | 1 | 0 |
| conflict | 0 | 1 |
| unstaged | 2 | 1 |

## Items
| repo | kind | number | stage | verdict | head | verdict_sha | updated_at | labels | title | url |
|---|---|---|---|---|---|---|---|---|---|---|
| tflaim/shuin | draft | 19 | needs-thomas | PASS | 246e1f1c | 246e1f1c | 2026-12-06T00:07:31Z | stage:needs-thomas | Fail when a SQL CHECK list drifts from its Python set | https://github.com/tflaim/shuin/pull/19 |
| tflaim/waybook | draft | 11 | blocked | BLOCKED | 8ada750c | 8ada750c | 2026-12-05T23:23:24Z | stage:blocked | Reject secret-shaped text \| in the source tree | https://github.com/tflaim/waybook/pull/11 |
| tflaim/shuin | draft | 20 | verifying | stale:PASS | c5e2c042 | bbbbbbbb | 2026-12-06T00:07:39Z | stage:verifying | Name the verifier when every required check passed | https://github.com/tflaim/shuin/pull/20 |
| tflaim/waybook | issue | 17 | brief | - | - | - | 2026-12-09T02:44:54Z | enhancement,stage:brief | Report warm-start entry and match counts, with an explicit empty signal | https://github.com/tflaim/waybook/issues/17 |
| tflaim/waybook | pr | 12 | conflict | none | ef539630 | - | 2026-12-05T23:23:25Z | stage:blocked,stage:building | Keep boolean parsing in the operation table | https://github.com/tflaim/waybook/pull/12 |
| tflaim/shuin | issue | 3 | unstaged | - | - | - | 2026-10-31T00:23:45Z | - | Gauntlet posts its verdict as a commit status on the PR head SHA | https://github.com/tflaim/shuin/issues/3 |
| tflaim/shuin | draft | 18 | unstaged | PASS | 43426bd8 | 43426bd8 | 2026-12-06T00:07:23Z | - | Let process-check reject a window that starts with a dash | https://github.com/tflaim/shuin/pull/18 |
| tflaim/waybook | issue | 16 | unstaged | - | - | - | 2026-12-09T02:45:13Z | - | Define a write-back command and contract so Waybook stores get content | https://github.com/tflaim/waybook/issues/16 |
