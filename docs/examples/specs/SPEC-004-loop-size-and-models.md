---
id: SPEC-004
title: The development loop matches its effort to the spec's size, with a model for each role
size: standard
status: approved
requirements: none
no_requirement_reason: Lowers the cost of building every feature; it serves the development process, not a product requirement.
feature: none
areas: []
approval:
  approved_by: Tunjibanj
  approved_on: 2026-11-27
  fingerprint: sha256:9edeca82cd73eda1b6a87f90a8a3870ca7e9749dd90b8f220562657bec34ed05
  independent_review: not done
---

# SPEC-004: The development loop matches its effort to the spec's size, with a model for each role

## 1. Summary
Building SPEC-001 took 47 agents and about two million tokens for four small
tasks, all on the most expensive model. Two changes cut that, both decided by
the CTO (design decisions, section 45). Neither changes a gate: the gates run
exactly as before for every size.

A model for each role. Planning and the reviews where a mistake costs most
use a heavy model; building and ordinary review use a mid model; routine
steps use a light one. A task that is still failing after three fix rounds
moves up to the heavy model.

Effort by size. The loop reads the size from the approved spec. Section 14
said every task is reviewed by the routed reviewers, and every pull request
by all four; the first now holds for Full specs only, and the second for
Standard and Full.

| Size | Planning step | After each task | Before the pull request |
|---|---|---|---|
| Mini | none: the whole spec is one task | fast gates | full gates; the task reviewer, and any other reviewer the routing selects |
| Standard | yes | fast gates | full gates; all four reviewers |
| Full | yes | fast gates and the routed reviewers, as today | full gates; all four reviewers |

"One review" for a Mini spec means one round, made by the task reviewer
together with any reviewer the routing selects.

The routing script still runs after every task for every size, because it
also holds the check that stops a spec smaller than Full whose change touches
a risky area. That check is unchanged.

For every size the fix rounds and the independent review of the whole change
stay as they are. The pull request report and the pipeline fix loop change
only as section 3 says. Every change
is still reviewed at least once before its pull request, and the CTO still
merges.

This spec is Standard size, not Mini, because it changes which reviewers the
pull request report insists on, and the report is what says a change is
ready for main.

## 2. Out of scope
- Any change to a gate, to the routing rules in `devtool_kit/routing.toml`,
  or to which areas count as risky.
- The model used in the CTO's own session for planning and writing specs.
- The independent second model.
- Keeping the full text of reviewers' reports after the next change is
  built. As today, the pull request keeps each verdict and not the text.

## 3. Behaviour

The loop: as the table in section 1 says.

The final review is done in one way, in both loop scripts: in `dev-loop.js`
in every round of the review of the whole change, and in `ci-fix-loop.js`
after every fix that passes the gates, in place of the review of the fix
alone that it does today. For every size:
1. The folder of reviewers' reports is emptied with
   `pr_report.py clear-reviews`, so that no report left by an earlier change
   or an earlier round can count. If the command does not succeed, the round
   ends there as failed: no reviewer is run and no report is built.
2. The reviewers are chosen. For a Standard or a Full spec, all four. For a
   Mini spec, the task reviewer and those the routing script names for the
   files changed since the base branch, the same base the report is given;
   all four if the routing script fails.
3. Each chosen reviewer reviews the whole change, from the base branch to
   the present commit.
4. Each report is saved with `pr_report.py save-review`. If a save does not
   succeed, the round ends as failed.
5. If any report is not a pass, the round ends as failed.

`ci-fix-loop.js` reads the spec's size in the same way as `dev-loop.js`. Its
check that stops a fix touching a risky area under a spec below Full size
stays as it is.

`pr_report.py clear-reviews` removes the four reviewers' reports and nothing
else. It leaves the independent review's report, which its own script
rewrites on every run. It fails when a report cannot be removed.

The pull request report (`devtool_kit/pr_report.py`):
1. The report script works out for itself which reviewers must have reviewed
   the whole change. It does not take this from the loop or from any file the
   loop writes.
2. For a Full or a Standard spec, all four reviewers are required, as today.
3. For a Mini spec, the task reviewer is required, and so is every reviewer
   that the routing rules select for the files changed since the base branch.
   The report script uses the same routing code and settings as the loop.
4. A required reviewer with no report, or with a verdict that is not a pass,
   makes the change not ready, as today.
5. A reviewer that is not required and has no report is shown as "not needed
   for this change" and does not block. If its report is there and is not a
   pass, the change is not ready.
6. If the spec's size is not one of the three, or the changed files or the
   routing settings cannot be read, all four reviewers are required.
7. If the change of a spec below Full size, Mini or Standard, touches a risky
   area, the change is not ready, and the report names the area.

## 4. What can go wrong
- A Mini change touches a file that calls for the security, payments or test
  reviewer: the routing rules select that reviewer, so the report requires it.
- A Mini change touches a risky area: the loop stops after the task, as
  today, and the report would also say not ready.
- The loop and the report disagree about who is required: the report decides.
  It computes the answer itself, so the loop cannot lower it.
- A report from an earlier change, or an earlier round, is still in the
  folder, a failing one among them: the folder is emptied before every final
  review, in both loop scripts. If a loop is interrupted after emptying it,
  reports are missing and the change is not ready.
- A report cannot be saved: the round fails, so a review that left no record
  never counts.
- The pipeline fails and a fix is made: the whole change is reviewed again,
  so the saved reports always describe the code as it now stands. This costs
  more reviews after a pipeline failure than today.
- The routing cannot be worked out: all four are required.
- The mid model cannot make a task pass: from the fourth fix round the heavy
  model takes over; after five rounds the task is blocked, as today.
- The light model misreports the result of a command: the pipeline on GitHub
  runs every gate again, whatever the loop was told.
- The spec's size is not one of the three: the loop stops before building.
- Not applicable, stated deliberately: no personal data, no money, no sign-in.

## 5. Acceptance criteria
- AC-1: In `.claude/agents/`, the files `spec-reviewer.md`, `security-reviewer.md` and `payments-reviewer.md` each set `model: opus`, and `task-reviewer.md` and `test-reviewer.md` each set `model: sonnet`.
- AC-2: `.claude/workflows/dev-loop.js` and `.claude/workflows/ci-fix-loop.js` each hold one table of models by role with exactly these values: plan `opus`, build `sonnet`, fix `sonnet`, fix from the fourth round on `opus`, routine `haiku`; and every agent step in both files either names a reviewer agent or takes its model from that table, each from the entry for its own role: the step that splits the spec takes plan, the first build of a task takes build, and the helper that runs one command takes routine; and from round four on the fix step takes the entry for the fourth round on, while rounds one to three take the fix entry, in each of three loops: the task loop and the whole-change loop of `dev-loop.js`, and the pipeline fix loop of `ci-fix-loop.js`.
- AC-3: `.claude/workflows/dev-loop.js` holds one table of effort by size with exactly three sizes: `mini` has no planning step, no reviewers after a task, and the task reviewer plus the routed reviewers before the pull request; `standard` has a planning step, no reviewers after a task, and all four reviewers before the pull request; `full` has a planning step, the routed reviewers after a task, and all four reviewers before the pull request; and the loop acts on the table: the planning agent is started only under the size's planning entry, and the reviewers after a task are run only under the size's entry for them.
- AC-4: `.claude/workflows/dev-loop.js` takes the size from the spec's header, and for a size that is not one of the three it stops as blocked before building anything; `.claude/workflows/ci-fix-loop.js` takes the size in the same way and for such a size stops before making a fix.
- AC-5: In `.claude/workflows/dev-loop.js` the fast gates after each task, the full gates before the pull request and the independent review of the whole change are run for every size: none of them is placed under a condition on the size.
- AC-6: In `.claude/workflows/dev-loop.js` the call to `route_reviewers.py` after each task, and the stop that follows when it reports a risky area for a spec that is not Full, are not placed under a condition on the size.
- AC-7: In `.claude/workflows/dev-loop.js`, for the size `mini` no planning agent is started and exactly one task is built, which covers every criterion of the spec; a list of tasks passed in by the caller is not used for that size.
- AC-8: In `.claude/workflows/dev-loop.js`, for the size `mini` the reviewers before the pull request are the task reviewer and those the routing script names for the whole change, and all four when the routing script fails; the routing script is called inside the loop over rounds of the whole change, with `--changed-since` set to the same base that is passed to `pr_report.py build`.
- AC-9: For a Standard spec, and for a Full spec, the pull request report is not ready when any one of the four reviewers has no report on the whole change.
- AC-10: For a Mini spec whose changed files call for no reviewer but the task reviewer, the pull request report is ready with a passing report from the task reviewer alone, all else being in order, and it shows each of the other three as "not needed for this change".
- AC-11: For a Mini spec whose changed files the routing rules send to another reviewer, the pull request report is not ready while that reviewer has no report, and names that reviewer; once that reviewer's passing report is saved it is ready, all else being in order.
- AC-12: For a Mini spec, a report that is not a pass from a reviewer that was not required makes the pull request report not ready.
- AC-13: For a spec whose size is not one of the three, and for a Mini spec when the changed files or the routing settings cannot be read, the pull request report requires all four reviewers.
- AC-14: For a Mini spec, and for a Standard spec, whose change touches a risky area, the pull request report is not ready and names the area; for a Full spec with the same change it is not made unready by that.
- AC-15: `pr_report.py clear-reviews` removes the four reviewers' reports, leaves the independent review's report and the other saved results in place, succeeds when the folder is empty or missing, and exits with failure when a report cannot be removed.
- AC-16: In `.claude/workflows/dev-loop.js`, inside the loop over rounds of the whole change, and in `.claude/workflows/ci-fix-loop.js`, after the gates pass on a fix, the call to `pr_report.py clear-reviews` comes before the reviewers are run and is not placed under a condition on the size; and in both, when it does not exit with success, the round is recorded as failed and the reviewers are not run in it.
- AC-17: For a Mini spec whose changed files the routing rules send to another reviewer, when a passing report from that reviewer is in the folder and `clear-reviews` is then run, the pull request report is not ready until that reviewer's report is saved again.
- AC-18: In `.claude/workflows/ci-fix-loop.js` the review after a fix is of the whole change, from the base to the present commit; its reviewers are all four for the sizes `standard` and `full`, and for `mini` the task reviewer and those the routing script names with `--changed-since` set to the base, or all four when that call fails; and the file no longer reviews the fix alone.
- AC-19: For a Mini spec and for a Standard spec, a required reviewer whose report is not a pass, or whose report holds no verdict that can be read, makes the pull request report not ready.
- AC-20: In both loop scripts each reviewer's report from the final review is saved with `pr_report.py save-review` before `pr_report.py build` is called, and a save that does not exit with success records the round as failed.

## 6. Test plan
| Criterion | Test | Kind |
|---|---|---|
| AC-1 | test_each_reviewer_agent_names_its_model | unit |
| AC-2 | test_loop_steps_take_their_model_from_one_table | unit |
| AC-3 | test_loop_effort_table_has_the_three_sizes | unit |
| AC-4 | test_loop_reads_the_size_and_stops_on_an_unknown_one | unit |
| AC-5 | test_gates_and_independent_review_do_not_depend_on_size | unit |
| AC-6 | test_risky_area_check_runs_for_every_size | unit |
| AC-7 | test_mini_builds_one_task_without_planning | unit |
| AC-8 | test_mini_final_reviewers_come_from_the_routing | unit |
| AC-9 | test_report_requires_all_four_for_standard_and_full | unit |
| AC-10 | test_report_for_mini_is_ready_with_the_task_reviewer_alone | unit |
| AC-11 | test_report_for_mini_requires_the_routed_reviewer | unit |
| AC-12 | test_report_for_mini_blocks_on_a_failing_extra_report | unit |
| AC-13 | test_report_requires_all_four_when_it_cannot_tell | unit |
| AC-14 | test_report_blocks_on_a_risky_area_below_full | unit |
| AC-15 | test_clear_reviews_empties_only_the_reports_folder | unit |
| AC-16 | test_loop_clears_the_reports_before_each_final_review | unit |
| AC-17 | test_an_old_passing_report_does_not_count_after_clearing | unit |
| AC-18 | test_pipeline_fix_loop_reviews_the_whole_change | unit |
| AC-19 | test_report_blocks_on_a_required_reviewer_that_did_not_pass | unit |
| AC-20 | test_both_loops_save_each_review_and_stop_when_a_save_fails | unit |

## 7. Open questions
None
