# Hoist Official — GitHub paper test

## Install once

1. Open the existing **NHL** repository in GitHub Desktop. Choose **Repository → Show in Explorer** (or Show in Finder on Mac).
2. Unzip this package. Copy the **contents** of its root into your existing NHL repository (the folder containing index.html). Merge the folders, never replace the existing repository or delete its current contents. Include the hidden `.github` directory. If `data/paper-test/` already exists, stop and reconcile its history before copying the six seed files; do not overwrite newer data.
3. The existing dashboard, update-data and update-odds workflows, and all source caches remain untouched.
4. In GitHub Desktop, review the new files, commit with message "Add Hoist daily paper test", then click **Push origin**. Make sure the files land on the repository's default branch.
5. Go to the repository on GitHub → **Actions** → **Hoist daily paper test** → **Run workflow**, select the default branch, and run it after 8 AM ET. Review the completed run and its logs.
6. Verify the records in `data/paper-test/` and the new `daily-report.json`. Today's (Dec 30) original 30 selections are already saved in the seed files; a Dec 30 test run should not duplicate them. The next day's live run is the first meaningful pregame integration test.

Workflow uses repository-scoped `contents: write` permissions. If GitHub refuses the bot's push, inspect Settings → Actions → General → Workflow permissions and default-branch protection. Do not disable branch protection merely to make this work. A protected branch may require a reviewed pull-request workflow or a repository-authorized credential. GitHub schedules execute on the default branch and may start late. Public repositories expose files committed to them, including this simulated testing data; keep the history private if you do not want that data public.

## Installed files

```
.github/workflows/paper-test.yml
scripts/hoist_paper_test.py
scripts/hoist_paper_test_excel.py
scripts/hoist_paper_test_gate.py
scripts/test_hoist_paper_test.py
scripts/requirements-paper-test.txt
data/paper-test/
    hoist-10x-performance.json
    hoist-50x-performance.json
    hoist-100x-performance.json
    Hoist-10x-Performance.xlsx
    Hoist-50x-Performance.xlsx
    Hoist-100x-Performance.xlsx
HOIST-PAPER-TEST-SETUP.md
```

The six seed files are exact copies of the existing saved history through December 30, 2026: 110 recorded parlays, 550 legs, of which 30 parlays and 150 legs are pending for Dec 30. Archive tabs remain preserved.

## Daily operation

- At about **8:07 AM Toronto time**, runs begin; retry checks run every thirty minutes in the morning/afternoon UTC window. Toronto time is checked inside Python to account for daylight saving time. Completed runs skip expensive work.
- Yesterday's and older pending selections are graded against the NHL public schedule and final boxscores. A missing, ambiguously matched or unplayed player is never assumed to have missed; unverifiable legs remain pending/unresolved. Real wagers are never placed.
- Capture is permitted only before the earliest scheduled game of the day. The workflow serves the checked-out repository HTML and JSON on localhost and renders the same fixed-target tabs in a headless Chromium session. It reads the actual visible combined odds and the exact leg identities/markets/thresholds embedded in the rendered cards. No bookmaker requests or user account/session access are performed. It validates the local board date, official day's schedule count, leg matchups, odds feed freshness and target ranges. The siteDataUpdated field on automated records uses the validated odds cache's updatedAt timestamp.
- If the checked-out odds snapshot is stale (more than 2 hours), missing today's games or player histories, the job records the gap and retries rather than guessing. Requirements for a fresh snapshot depend on the existing data/odds update workflows continuing to run successfully.
- The first successfully observed recommendation for each date/category/strategy/size is locked in. Identical selections across different strategies remain separate, with their original UUIDv5 scheme. Explicitly unavailable combinations are recorded and retried only before puck drop. No after-the-fact reconstruction.
- JSON saves happen independently of the spreadsheet step. Git commits successfully verified changes even when another checkpoint fails. A failed/incomplete run remains visible in Actions.
- The current Excel layout, formulas, GUIDs, red/green status formatting and archive tabs are preserved. Excel recalculates on opening; the generated `daily-report.json` has independently computed statistics without relying on spreadsheet cached formula values.
- `workbook-sync.json` records hashes for the canonical JSON and corresponding XLSX, so an out-of-sync workbook is retried. A Git push conflict retries via rebase; conflicting changes are not overwritten.
- Once the new workflow's next actual live capture and grading have been verified, treat the GitHub records as canonical. Do not run both sets of writers indefinitely. The existing ChatGPT scheduled tasks should then be changed to read/report from GitHub rather than independently capture and mutate the old Library files. Until that cutover, those Library records remain separate.

## Offline regression test

From the repository root with Python 3.12, install dependencies and run:

```shell
python -m pip install -r scripts/requirements-paper-test.txt
python scripts/test_hoist_paper_test.py
```

The bundled tests verify seed records, GUIDs, exact pregame validation, mocked final NHL results, pending/unresolved semantics and Excel append/idempotence on disposable copies. A live GitHub Actions run is needed for real schedule/boxscore access, current site markup compatibility, browser installation and repository permissions; these could not be tested from the preparation environment.

Official Actions workflow reference:
https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax
