---
id: SPEC-005
title: A change to product code needs an approved spec
size: mini
status: approved
requirements: none
no_requirement_reason: Enforces the development method; it serves every requirement and belongs to none.
feature: none
areas: []
approval:
  approved_by: Tunjibanj
  approved_on: 2026-11-27
  fingerprint: sha256:1099b4ab3411865252942cb6bf4bf88812f446fd59a9c083c543acf446b67002
  independent_review: not required
---

# SPEC-005: A change to product code needs an approved spec

## 1. Summary
"No code without an approved spec" is today a written rule. Nothing stops a
session from writing product code on a branch, passing every gate and opening
a green pull request with no spec behind it. This spec makes the rule a
check, run with the spec check (gate 6) on the developer's machine and in the
pipeline on GitHub, where no session can leave it out.

The check, `devtool_kit/check_change_has_spec.py`, looks at the files changed
since the branch left main:

- If none of them is product code, it passes.
- If product code changed, the same change must add, in a test file, at least
  one tag naming a criterion that an approved spec really has
  (`proves: SPEC-NNN AC-N`). Otherwise it fails and names the files.

What counts as changed: every file added, altered, removed or renamed since
the point where the branch left main, together with what is in the working
folder and not yet committed, tracked or not. So the check sees product code
before it is committed, and deleting product code needs a spec too.

What counts as product code is decided from the file itself, by the routing
settings already in use (`devtool_kit/routing.toml`): every file is product
code unless it lies in the tooling's own folders (`tooling`) or is a document
(`ignore`). A folder nobody has named yet therefore counts as product code.

What counts as a tag: one on a line that the change adds, in a file that the
criteria check (`devtool_kit/check_criteria.py`) treats as a test file. A tag
written in a product file or in a document does not count.

One exception: the library update service. SPEC-002 lets its routine updates
through without a spec of their own. So when the pipeline is running for that
service (GitHub gives the actor as `dependabot[bot]`) and every product file
in the change is a dependency file, the check passes. The dependency files
are exactly `pyproject.toml`, `uv.lock`, `package.json`, `package-lock.json`,
`pnpm-lock.yaml` and `yarn.lock`, in any folder. Anyone else who changes those
files needs a spec: adding a library is a change like any other.

The change is measured from the point where the present commit left
`origin/main`, or `main` where there is no `origin/main`. On main itself,
with nothing uncommitted, nothing has changed, so the check passes; product
code written there and not yet committed is a change like any other. If neither can be found, or git
cannot be asked, or the routing settings cannot be read, the check fails: it
does not pass a change it cannot see.

Known limits, for the CTO. The check proves that a spec stands behind a
change, not that it is the right spec: a tag for any approved spec satisfies
it, and whether the tests are good is for gate 9 and the test reviewer. An
update from the update service that is a major version jump passes this
check, although SPEC-002 says it needs a spec of its own; that remains the
CTO's decision at the merge. This spec does not cover changes to the tooling,
which the guard and the security reviewer cover.

Added on 2026-11-28, by the CTO's decision (design decisions, section 50).
This spec was the first one built by the changed loop, and that run showed
three faults in the loop. They are repaired as part of this spec.

Lessons from the final review. The loop recorded a lesson when a reviewer
required a fix after a task, and not when one required a fix in the final
review of the whole change. Now it records one there too, for each reviewer
that required a fix, in both loop scripts.

The result of a command. The step that runs one command looked for the
command's result line at the very end of what the agent reports. An agent
that added a remark after it made the result unreadable, and the loop then
said the independent review was "not done" when it was done. Now every
request the loop makes has an id of its own, and the result line carries it:
`LOOP_EXIT_CODE[` the id `]=` and the exit code. The step takes the last line
carrying its own id, wherever it stands in the report, and no other line: so
a remark after it does no harm, and a line printed by the command itself,
which cannot know the id, is never taken for the result. The loop's own
summary says of the independent review: "done" when its script ended with 0;
"not done" when it ended with 3; "failed" with the number when it ended with
anything else; and "could not be read" when the result could not be read.

Fewer agents to run commands. Every command the loop runs costs a whole
agent, and in the first run 28 of 37 agents did nothing but run one command
each. Jobs that always run together are now run by one script,
`devtool_kit/loop_step.py`, in one command, so one agent carries one answer.

The answer is a structured sheet, written by the script:
1. The loop gives each request an id of its own, made of the spec's id, the
   loop script's name, the step's name, the round (0 where there is none) and
   the attempt, such as `SPEC-005-dev-loop-start-review-2-1`. The script
   hands the id back. A second attempt is a new request with a new id.
2. The script prints exactly one result line: `LOOP_STEP_RESULT=` followed
   by one JSON object on that line, holding the `id`, the `step`, `details`
   (the path of a folder, see rule 3), and `jobs`: an object with one entry for
   each job under the job's own name, each holding that job's `exit_code` (a
   whole number) and its `value`. The value is the one short answer the loop
   needs from that job, at most 200 characters on one line: the branch's
   name, the spec's size, the tooling setting, the reviewers the routing
   named. For a job with no such answer it is empty. A job whose answer is
   longer than that, or runs over more than one line, is reported as failed,
   with exit code 1 and an empty value: an answer is never cut short and
   passed on as if it were whole.
3. The line is small whatever the jobs print: at most 2,000 characters.
   Everything a job printed goes to a file of its own, named after the job,
   in a folder for that request under `.devtool_kit/steps/`. The sheet gives the
   path of that folder as `details`. When a job fails, the loop hands the
   fixer the path of that job's file, not its text.
4. Nothing a job prints is on the result line, so it cannot be taken for a
   result line or for another job's result.
5. The jobs of a step run one after another, in the order listed below, and
   every one runs whatever the others returned. What the loop then does with
   a failure is decided by the loop script, as before.
6. The loop accepts a sheet only if it is valid JSON, carries the id and the
   step the loop asked for, and holds exactly the jobs the loop expects, each
   with a whole-number exit code. Anything else is "could not be read",
   which is never a pass.
7. When a step could not be read it is tried once more, as today. If it
   still cannot be read, the rounds end with that reason and no fixer is
   sent, as design decisions section 49 decided for a result nobody could
   read. Two steps are never tried twice, because running them again costs
   money or acts on GitHub: the one holding the independent review, and in
   `dev-loop.js` the one that pushes the branch and opens the pull request.

The steps, and the jobs in each, in the order they run:
- `prepare`, in `dev-loop.js`, before anything is built: `spec` (the spec
  check), `branch` (its name), `tooling` (the setting) and `size`;
- `start-review`, in both loop scripts, at the start of a final review:
  `clear` (emptying the reports folder), `routing` (asking the routing
  script, for a Mini spec only) and `diff` (writing the diff);
- `save-reviews`, in both loop scripts, after the reviewers: one job for
  each reviewer whose report is saved, under the reviewer's name;
- `finish`, in `dev-loop.js`, after the final review: `independent` (the
  independent review) and then `report` (the pull request report, which
  reads what the independent review wrote).
What each job does and what the loop does when a job fails are unchanged. In
particular, when the reports folder cannot be emptied the round fails and no
reviewer runs, and when a report cannot be saved the round fails (SPEC-004).

Not done, as a known limit: a file whose name holds a letter outside plain
English is misread by the check of this spec, so such a document would be
taken for product code. No such file exists, and the error is on the strict
side.

## 5. Acceptance criteria
- AC-1: When a change adds, alters, removes or renames a product file and adds no tag in a test file for an approved spec, the check exits with failure and prints the product files that have no spec behind them; this holds whether the product file is committed, changed and not committed, or new and not yet tracked.
- AC-2: When that same change also adds, in a test file, a line carrying a tag for a criterion of an approved spec, the check exits with success. None of these counts: a tag for a spec that is still a draft; a tag for a spec that does not exist; a tag for a criterion the approved spec does not have; a tag that was already on main and was not added by the change; and a tag added in a product file or a document that is not a test file.
- AC-3: When a change touches only documents and the tooling's own folders, as `devtool_kit/routing.toml` defines them, the check exits with success; a file in a folder that is neither counts as product code.
- AC-4: When the environment variable `GITHUB_ACTOR` is `dependabot[bot]` and every product file in the change is one of `pyproject.toml`, `uv.lock`, `package.json`, `package-lock.json`, `pnpm-lock.yaml` and `yarn.lock`, the check exits with success with no tag; it exits with failure when one other product file changes with them, and when the same change is made with any other value of that variable or with none.
- AC-5: The change is measured from the commit where the present commit and `origin/main` part, or `main` when there is no `origin/main`, so that work merged to main after the branch began is not counted as part of the change; when the present commit is on main with nothing uncommitted the check exits with success, and with uncommitted or untracked product code there, and no tag added in a test file for an approved spec, it exits with failure; and when neither exists, or git cannot be asked, or the routing settings cannot be read, it exits with failure and says why.
- AC-6: In `devtool_kit/gates.toml` the spec check (gate 6) runs `python3.12 devtool_kit/check_change_has_spec.py` as one of its commands, after the two it has today.
- AC-7: In `.claude/workflows/dev-loop.js` and in `.claude/workflows/ci-fix-loop.js`, when a reviewer requires a fix in the final review of the whole change, a lesson is recorded for that reviewer with `lessons.py add --event must-fix`, in every round in which it happens.
- AC-8: In both loop scripts each request to run one command has an id that no other request in the run has, and the step reads the command's exit code only from a line `LOOP_EXIT_CODE[id]=` carrying that id, wherever the line stands in what the agent reports, and from the last such line when there are several. A remark by the agent after the line does not make it unreadable; and a line `LOOP_EXIT_CODE=0`, or one carrying another id, printed by the command itself is not taken for the result, so that when the real line is missing the command is reported as could not be read. The result of `dev-loop.js` gives the independent review as "done" when its script ended with 0, "not done" when it ended with 3, "failed" with the number when it ended with any other number, and "could not be read" when the result could not be read.
- AC-9: `devtool_kit/loop_step.py`, for each of the steps `prepare`, `start-review`, `save-reviews` and `finish`, prints exactly one line beginning `LOOP_STEP_RESULT=`, followed on that line by one JSON object holding the `id` it was given, the `step`, `details`, and `jobs` with one entry under each job's own name, each holding a whole-number `exit_code` and a `value` of at most 200 characters on one line. The jobs run one after another in the order the Summary lists, `independent` before `report`; when one job fails the others are still run and each is reported as it ended. Everything a job printed is in a file named after the job in the folder that `details` gives the path of. A job whose answer is longer than 200 characters, or runs over more than one line, is reported with exit code 1 and an empty value. The line is at most 2,000 characters when every job prints ten thousand lines; and a job that prints text looking like a result line leaves the printed result exactly one such line with every job reported as it ended.
- AC-10: In both loop scripts a sheet is accepted only when it is valid JSON, carries the id and the step that were asked for, and holds exactly the jobs expected, each with a whole-number exit code. A sheet with another id, with another step, with a job missing, with a job that was not expected, with an exit code that is not a whole number, or that is not valid JSON, is reported as could not be read, and no job in it is taken as passed.
- AC-11: Each of the four steps is run as one command through `devtool_kit/loop_step.py` and no longer as a command for each job: `prepare` and `finish` in `dev-loop.js`, and `start-review` and `save-reviews` in both loop scripts. Each request's id is made of the spec's id, the loop script's name, the step's name, the round and the attempt, so that no two requests in one run carry the same id, a second attempt included.
- AC-12: In both loop scripts, when the job `clear` ended with a number other than 0 the round is recorded as failed and no reviewer runs, and when the job for any reviewer in `save-reviews` ended with a number other than 0 the round is recorded as failed; and when the sheet of `start-review` or of `save-reviews` still cannot be read after the second attempt, the rounds end with that reason, no reviewer runs on an unread `start-review`, and no fixer is sent. When a job of a step failed and a fixer is sent, what the fixer is given holds the path of that job's file and not the text the job printed.
- AC-13: When a step could not be read it is run once more, with a new id, and then given up as could not be read; when that step is `prepare`, the run ends there and no builder runs; but the step `finish`, which holds the independent review, and in `dev-loop.js` the step that pushes the branch and opens the pull request, are each run once only.

## 6. Test plan
| Criterion | Test | Kind |
|---|---|---|
| AC-1 | test_product_code_without_a_spec_fails | unit |
| AC-2 | test_a_new_test_tagged_for_an_approved_spec_passes | unit |
| AC-3 | test_documents_and_tooling_need_no_spec | unit |
| AC-4 | test_dependency_files_alone_need_no_spec | unit |
| AC-5 | test_the_change_is_measured_against_main_and_fails_when_it_cannot_be | unit |
| AC-6 | test_the_spec_gate_runs_the_check | unit |
| AC-7 | test_the_final_review_records_a_lesson_for_each_must_fix | unit |
| AC-8 | test_the_result_line_is_found_anywhere_and_the_summary_says_what_happened | unit |
| AC-9 | test_a_step_prints_one_sheet_with_each_job_under_its_own_name | unit |
| AC-10 | test_the_loop_accepts_only_the_sheet_it_asked_for | unit |
| AC-11 | test_the_four_steps_each_run_as_one_command | unit |
| AC-12 | test_a_failed_clearing_or_saving_still_fails_the_round | unit |
| AC-13 | test_a_step_is_tried_again_unless_it_must_run_once | unit |
