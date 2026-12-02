# devtool_kit

The check scripts of the development method. They decide pass or fail and
contain no AI. The loop runs them on the developer's machine; the pipeline on
GitHub runs the same scripts as the final word.

Python 3.12, standard library only. Run everything from the repository root.

| Script | What it does | Run |
|---|---|---|
| `check_spec.py` | Checks specs against the spec rules, including the tamper check on approved specs | `python3.12 devtool_kit/check_spec.py` |
| `approve_spec.py` | Runs the strict check, then marks a spec approved and writes the stamp (who, date, fingerprint). Run only on the CTO's instruction; every run asks for confirmation. | `python3.12 devtool_kit/approve_spec.py docs/specs/SPEC-001-short-name.md` |
| `run_gates.py` | Runs the quality gates in fixed order and reports PASS, FAIL or INCOMPLETE. `gates.toml` says which command runs each gate for each part. | `python3.12 devtool_kit/run_gates.py full` |
| `check_criteria.py` | Fails unless every acceptance criterion of every approved spec has a tagged test that passed. A test is tagged with a comment such as `proves: SPEC-012 AC-3`. | `python3.12 devtool_kit/check_criteria.py` |
| `run_unittests.py` | Runs the devtool_kit tests and saves the results to `.devtool_kit/test-results/`, where `check_criteria.py` reads them | `python3.12 devtool_kit/run_unittests.py` |
| `route_reviewers.py` | From the files a change touches, names the reviewer agents it needs (rules in `routing.toml`). With `--spec`, fails a change that touches a risky area under a spec that is not Full. | `python3.12 devtool_kit/route_reviewers.py --changed-since main` |
| `review_records.py` | Keeps a record of each review of a spec, tied to the fingerprint of the text reviewed, in `docs/specs/reviews/`. The approval command and the spec check read these. | `python3.12 devtool_kit/review_records.py show docs/specs/SPEC-001-short-name.md` |
| `independent_review.py` | Asks a second model (Codex) to review a spec or a whole change, read-only. If it cannot be reached the outcome is recorded as "not done", never as done. | `python3.12 devtool_kit/independent_review.py spec docs/specs/SPEC-001-short-name.md` |
| `guards.py` | Called by Claude Code before every edit and shell command. Denies changes to a spec's approval, to review records and saved results, pushes to main and merges; asks the CTO before any change to this tooling or before a check is silenced. | (run by the hooks) |
| `pr_report.py` | Builds the pull request report and the blocked report from what the scripts saved: gate results, criteria and their tests, the reviewers' verdicts, and changes only the CTO should allow | `python3.12 devtool_kit/pr_report.py build --spec <spec> --base main` |
| `status.py` | Prints where the work stands: branch, specs, last gate run, blocked tasks. Shown at the start of every session. | `python3.12 devtool_kit/status.py` |
| `lessons.py` | The lessons inbox, `docs/lessons.md`: add a lesson, list the open ones, close one that was promoted or dismissed | `python3.12 devtool_kit/lessons.py list` |
| `check_change_has_spec.py` | Fails a change to product code that adds no test tagged for a criterion of an approved spec. Measured from where the branch left main, uncommitted work included; documents and the tooling's folders need no spec. Runs with gate 6. | `python3.12 devtool_kit/check_change_has_spec.py` |
| `check_line_limits.py` | Keeps `CLAUDE.md` within 250 lines and each area rule file within 40, and requires every written rule to name the lesson it came from. Runs with gate 6. | `python3.12 devtool_kit/check_line_limits.py` |
| `map.py` | The code map, built with graphify with all AI use switched off. `refresh` rebuilds it when stale; `connects <file>` says what uses a file, what tests it and what it uses. | `python3.12 devtool_kit/map.py connects api/app/orders.py` |
| `check_gaps.py` | Gate 10. Nine gap checks: requirements with no spec, specs with no requirement, criteria with no passing test, code no spec points to, approvals that no longer match, and open lessons on changed code. Three more come with the first API code. Settings in `gaps.toml`. | `python3.12 devtool_kit/check_gaps.py` |
| `merge_pr.py` | Checks that a pull request may be merged (open, no conflict, the pipeline's "CI passed" check succeeded on the latest commit, nothing failed or still running, the report says ready) and merges only if every condition holds. Run only on the CTO's instruction; every run asks for confirmation. Use this, not the button on the website. | `python3.12 devtool_kit/merge_pr.py check 12` |
| `ci_status.py` | Watches the pipeline for a pull request. `wait` asks GitHub until it has finished on the latest commit; `failures` reads the failed run and writes a short summary of which gate failed and what it printed. Read-only. Used by the `ci-monitor` skill and the `ci-fix-loop` loop. | `python3.12 devtool_kit/ci_status.py wait 12` |
| `check_github_settings.py` | Asks GitHub whether alerts for vulnerable libraries and security updates are switched on for the repository. Fails if either is off. Run by hand and at the trial runs. | `python3.12 devtool_kit/check_github_settings.py` |

Options for `check_spec.py`:

- no arguments: every spec in `docs/specs/`
- a file path: that spec only
- `--for-approval`: the strict check used before approval (open questions must read "None")

Options for `run_gates.py`:

- `fast`: the gates run after each task (1, 2, 3, 6, 7)
- `full`: all ten, run before a pull request and in the pipeline
- `--parts api,devtool_kit`: only these parts; `--changed-since main`: only parts with changed files
- exit code 0 for PASS, 1 for FAIL, 2 for INCOMPLETE (a gate is not built yet)
- the last result is saved to `.devtool_kit/gates-last.json` (not in git)

Tagging a test with the criterion it proves:

    def test_cancel_twice_is_harmless():
        # proves: SPEC-012 AC-3

The tag belongs to the test it is inside, or to the next test below it. One
tag may name several criteria of one spec. Test results are read as JUnit XML
from `.devtool_kit/test-results/`; each part's test command must write its
results there.

Three more tags, read by the gap check. Each tagged test must pass:

    # access: GET /orders/{id}              who may call this endpoint
    # access-rule: orders                   the table's access rule, tested against the database directly
    # duplicate-request: api/app/refunds.py   the same request sent twice

Tests for the scripts themselves:

    python3.12 devtool_kit/run_unittests.py

