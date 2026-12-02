---
id: SPEC-003
title: Reuse gate evidence for parts that have not changed
size: standard
status: approved
requirements: none
no_requirement_reason: Keeps the pipeline fast as parts are added; it serves the development process, not a product requirement.
feature: none
areas: []
approval:
  approved_by: Tunjibanj
  approved_on: 2026-11-27
  fingerprint: sha256:2cca9869cc55f6e48e44d9734e3a950328440c24ecfa4504b8eb4ee724ca3f79
  independent_review: not done
---

# SPEC-003: Reuse gate evidence for parts that have not changed

## 1. Summary
Today every pull request runs every gate for every part of the repository.
With two parts that takes three minutes; with five it would take many times
longer, most of it spent re-checking code the pull request did not touch.

This spec makes the gate runner keep the evidence that a part passed its
gates, and reuse it for as long as that evidence was made from exactly the
files now present. A part whose files have not changed is not checked again;
a part whose files have changed, in any way, is. The gates that look at the
whole repository still run every time, and still see every part's test
results.

This implements the rule set in design decisions, section 11: a change to one
part does not rerun the others. It also changes sections 14 and 36, which say
the pipeline reruns all ten gates on every pull request: for a part whose
files have not changed, the pipeline now relies on evidence from the run that
last checked those exact files. The CTO decided this (sections 43 and 44).

## 2. Out of scope
- Running the parts on separate machines at the same time. One job runs the
  parts one after another; reuse is what makes it fast.
- Reusing evidence for the gates that look at the whole repository (the
  secret scan, the security scan, the spec check, criteria have tests, the
  gap check). They always run.
- Reuse between the steps of one pull request. A pull request reuses
  evidence saved on main; it saves none of its own.
- Any change to what a gate checks or to when a gate passes.

## 3. Behaviour

Evidence:
1. Evidence for a part is a record that gates of that part passed. It holds
   the part's name, its fingerprint, the number and result of each gate it
   covers, the part's saved test results, the commit, and whether there were
   uncommitted changes when it was saved.
2. Evidence is saved for a part only at the end of a run in which every
   reusable gate of that part that the run was asked for ran and passed. A
   part with a reusable gate that failed, was not built, or was itself reused
   saves nothing. The dependency scan is not a reusable gate: its result
   neither allows nor prevents saving.
3. When a reusable gate of a part runs and fails, the evidence kept on disk
   for that part is removed, unless the run was made with `--no-save`.
4. The dependency scan (gate 5) is never covered by evidence and is never
   reused. Its result depends on the public list of known holes, which
   changes daily while the files stay the same. It runs whenever the run's
   set of gates includes it, which today is the full set and not the fast set.
5. Evidence saved by a fast run covers only the fast gates. Evidence is
   reused only when it covers every reusable gate the present run asks for:
   evidence from a full run serves a fast run, and evidence from a fast run
   does not serve a full run.
6. The part's fingerprint is computed again after its gates have run.
   Evidence is saved only if it equals the fingerprint computed before they
   ran, so that a file changed while the gates were running leaves no
   evidence.

The fingerprint:
1. A part's fingerprint is computed from the exact content and path of every
   file that git tracks, or would track, in: the part's own folders, as listed
   for that part in `devtool_kit/gates.toml`; any further files or folders
   listed for that part there as `also_reads`, for things its gates read
   outside its own folders; the folder `devtool_kit/`; and the file
   `.github/workflows/ci.yml`.
2. Changing, adding, removing or renaming any one of those files gives a
   different fingerprint. A change anywhere else in the repository does not.
3. Files that git ignores are not part of it.
4. For the part `devtool_kit`, `also_reads` lists the folders `.github/` and
   `.claude/` and the file `docs/specs/TEMPLATE.md`. Its tests read the
   library update settings, the pipeline file, the development loop and the
   spec template, all of which lie in those places.
5. The list is kept correct by a test: the tooling's tests reach a real
   repository file outside `devtool_kit/` only through one helper, and that
   helper refuses a file that is neither listed in `also_reads` nor inside a
   folder listed there. A test fails when a file under `devtool_kit/tests/`
   refers to the repository root in any other way: by `KIT.parent`, by
   `parents[...]`, or by a tooling module's `REPO_ROOT`. A path that is built
   and never opened counts as well, so that the test need not judge use.

Reuse:
1. Before running a part's gates, the runner computes the part's fingerprint
   and looks for evidence carrying exactly that fingerprint. There is no
   nearest match: evidence with any other fingerprint is treated as absent.
2. If such evidence exists, can be read in full, records PASS for every gate
   it covers, holds test results that can be read as test results, and covers
   the reusable gates this run asks for, those gates are not run. Each is reported as REUSED, with
   the commit the evidence came from, and counts as passed. The part's saved
   test results are put back where the whole-repository gates read them.
3. Otherwise the part's gates run as they do today.
4. The whole-repository gates run in every case, after the parts.
5. With the option `--fresh`, no evidence is looked for and none is reused;
   everything runs. Rules 2 and 3 under Evidence still apply at the end.
6. With the option `--no-save`, evidence may be reused but none is saved or
   removed.

Where evidence is kept:
1. On disk it is kept under `.devtool_kit/evidence/<part>/`, which git ignores, one record for
   each part: saving replaces the record that was there.
2. On the developer's machine the same folder is used, so that the fast gates
   after each task skip parts that have not changed. The development loop's
   full run before a pull request is made with `--fresh`.

The pipeline:
1. The pipeline keeps each part's evidence folder in GitHub's cache under a
   key made of the part's name and its fingerprint, as printed by the runner
   itself. Only an exact key is restored.
2. On a pull request the pipeline restores evidence and runs with
   `--no-save`. A pull request therefore reuses only evidence saved on main,
   and cannot save evidence that a later run would trust.
3. On a push to main the pipeline restores evidence, runs with reuse, and
   saves the evidence of any part that ran and passed.
4. Once a week, and whenever it is started by hand, the pipeline runs on main
   with `--fresh`.
5. The pipeline deletes nothing from GitHub's cache and keeps its read-only
   access (design decisions, section 36). Evidence for a part that fails in a
   fresh run stays in the cache under its fingerprint until a file in that
   fingerprint changes, which any repair of the failure does.
6. The session status (`devtool_kit/status.py`) shows the result of the
   latest run on main and of the latest fresh run. GitHub's own notice of a
   failed run to the repository's owner is relied on; it is not built or
   tested here.

What is shown:
1. The runner's printed result, its saved result file and the pull request
   report each show, for every reused check, that it was reused and from
   which commit, marked as having had uncommitted changes where that was so.
2. The pipeline status reader (`devtool_kit/ci_status.py`) reads a run that
   contains reused checks: a reused check is not a failure and is not skipped
   in its summary.
3. The pull request report lists every commit of the change that altered a
   file under `devtool_kit/` or `.github/`, including a commit whose
   alteration a later commit undid.

## 4. What can go wrong
- No evidence exists for the fingerprint, because a file changed, the
  evidence was never saved, or GitHub discarded it: the part's gates run.
- The evidence cannot be read, is incomplete, lacks its test results, or
  names a different part or fingerprint than expected: it is ignored and the
  part's gates run. Unreadable evidence is never treated as a pass.
- A reusable gate fails: the part's evidence on disk is removed and none is
  saved.
- A file changes while the gates are running: the fingerprint after the run
  differs from the one before, and no evidence is saved.
- Two runs overlap on one machine: this is not prevented. One developer
  works on one machine, and the pipeline gives each run its own machine.
- A fresh run on main fails for a part while passing evidence for the same
  fingerprint is in GitHub's cache: the evidence is not deleted, so until the
  repair lands, other runs can still reuse that pass. The CTO has accepted
  this (section 44); the session status shows the failed fresh run.
- A check script, a gate setting or the pipeline file changes: every part's
  fingerprint changes, so every part runs again.
- A part's gates read a file that is neither in its folders nor listed in
  `also_reads`: a change to that file would not be noticed. Adding such a
  dependency without listing it is a fault for a reviewer to catch; the
  weekly fresh run is the backstop.
- A test's result depends on something outside the fingerprint, such as the
  date, the network, or a new release of something not pinned: reuse would
  hide a failure. The weekly fresh run finds it, and the failure is a lesson
  to record.
- A pull request tries to plant false evidence for a later run to trust: a
  pull request run saves nothing, as long as the pull request leaves the
  pipeline file alone.
- A pull request alters the pipeline file in one commit so that its run saves
  false evidence, and undoes the alteration in the next: this is not
  prevented. The CTO has accepted the risk (section 44). What stands against
  it: the guard asks the CTO before an agent changes the pipeline file, the
  CTO reviews every pull request, and the report lists every commit that
  touched the tooling or the pipeline, undone or not.
- A change merged to main alters the pipeline file so that main saves false
  evidence: that is a tooling change, listed for the CTO in the pull request
  report before it is merged. This spec adds no protection beyond that.
- Not applicable, stated deliberately: no personal data, no money, no sign-in.

## 5. Acceptance criteria
- AC-1: A part's fingerprint changes when a file in the part's folder is changed, added, removed or renamed; when a file listed for the part as `also_reads` changes; when a file under `devtool_kit/` changes; and when `.github/workflows/ci.yml` changes.
- AC-2: A part's fingerprint does not change when a file outside the places named in AC-1 changes: a file in another product part's folder, a document other than one listed for the part, or a file that git ignores; and in `devtool_kit/gates.toml` the part `devtool_kit` lists `.github/`, `.claude/` and `docs/specs/TEMPLATE.md` as `also_reads`, so that a change to the template or to any file in those two folders changes that part's fingerprint.
- AC-3: When evidence with the part's current fingerprint exists, records PASS for every gate it covers and covers the reusable gates asked for, the runner does not run that part's reusable gate commands, reports each as REUSED with the commit of the evidence, and counts them as passed in the overall result.
- AC-4: When the only evidence has a different fingerprint, the runner runs the part's gates; when the only evidence was saved by a fast run, a full run runs the part's gates; and evidence saved by a full run is reused by a fast run.
- AC-5: After a run in which all of a part's gates ran and passed, one evidence record for that part exists in its evidence folder with the current fingerprint, the current commit, whether there were uncommitted changes, and the gates it covers, gate 5 not among them; a run that reused a part's evidence does not rewrite it; and when a file of the part changes while its gates run, no evidence is saved.
- AC-6: After a run without `--no-save` in which one of a part's reusable gates failed, no evidence exists on disk for that part, although valid evidence existed before the run; and a failure of gate 5 alone neither removes the part's evidence nor prevents it being saved, while the run's overall result is still a failure.
- AC-7: When a part's evidence is reused, that part's test results are restored, so that a criterion proven by one of its tests is reported as proven by the criteria check in the same run.
- AC-8: Evidence that is not valid JSON, that lacks a gate result or its test results file, that records any result other than PASS for a gate it covers, whose test results cannot be read as test results, or that names another part or another fingerprint, is ignored: the part's gates run.
- AC-9: With `--fresh`, the runner runs every part's gates although valid evidence exists, and saves evidence afterwards; with `--no-save`, the runner reuses valid evidence but neither saves nor removes any.
- AC-10: The whole-repository gates run whether or not any part was reused; a full run runs each part's dependency scan although the part's other gates were reused; a fast run does not run it.
- AC-11: The printed result, the saved result file and the pull request report mark each reused check as reused and give the commit it came from, with a mark when the evidence was saved with uncommitted changes.
- AC-12: The pipeline status reader, given the output of a run with reused checks and one failed gate, reports the failed gate, includes every reused check in its summary, and does not report a reused check as failed.
- AC-13: `.github/workflows/ci.yml` takes the cache key for each part from the runner's own fingerprint command and gives no fallback key; runs pull requests with `--no-save` and has no step that saves evidence for them; saves evidence only on main; runs with `--fresh` on a weekly schedule and when started by hand; grants no permission beyond `contents: read` and has no step that deletes a cache entry; and pins every outside action it uses to a full commit id.
- AC-14: The session status shows the result of the latest pipeline run on main and of the latest fresh run, and says so plainly when GitHub cannot be asked.
- AC-15: The helper through which the tooling's tests reach a repository file outside `devtool_kit/` returns a file that is listed in `also_reads` or lies inside a folder listed there, and refuses any other; and a test fails when a file under `devtool_kit/tests/` other than the helper refers to the repository root by `KIT.parent`, by `parents[...]` or by a tooling module's `REPO_ROOT`, whether or not the path is opened, and passes on the tooling's tests once they use the helper.
- AC-16: The pull request report lists a commit that altered a file under `devtool_kit/` or `.github/` although a later commit of the same change undid the alteration.
- AC-17: `.claude/workflows/dev-loop.js` runs the full gates before a pull request with `--fresh`.

## 6. Test plan
| Criterion | Test | Kind |
|---|---|---|
| AC-1 | test_fingerprint_changes_with_the_part_what_it_reads_the_tooling_or_the_pipeline | unit |
| AC-2 | test_fingerprint_ignores_other_parts_documents_and_ignored_files | unit |
| AC-3 | test_matching_evidence_is_reused_and_the_gates_do_not_run | unit |
| AC-4 | test_evidence_for_other_files_or_fewer_gates_is_not_reused | unit |
| AC-5 | test_evidence_is_saved_only_when_every_gate_ran_and_passed | unit |
| AC-6 | test_a_failed_gate_removes_the_parts_evidence | unit |
| AC-7 | test_reused_evidence_restores_the_test_results_for_the_criteria_check | unit |
| AC-8 | test_unreadable_or_incomplete_evidence_is_ignored | unit |
| AC-9 | test_fresh_runs_everything_and_no_save_leaves_evidence_alone | unit |
| AC-10 | test_whole_repository_gates_and_the_dependency_scan_always_run | unit |
| AC-11 | test_reused_checks_are_shown_with_their_commit | unit |
| AC-12 | test_pipeline_status_reader_handles_reused_checks | unit |
| AC-13 | test_pipeline_reuses_from_main_only_and_runs_fresh_weekly | unit |
| AC-14 | test_session_status_shows_the_latest_run_on_main | unit |
| AC-15 | test_tooling_tests_read_outside_files_only_from_the_list | unit |
| AC-16 | test_report_lists_tooling_commits_even_when_undone | unit |
| AC-17 | test_loop_runs_the_gates_fresh_before_a_pull_request | unit |

## 7. Open questions
None
