---
name: ci-monitor
description: Watch the GitHub pipeline (CI, GitHub Actions, the checks on a pull request) for the project, explain the result in plain terms, and when it failed read the log, find the cause and loop it back to be fixed until it passes. Use this whenever the CTO asks about the pipeline or a pull request's checks in any wording - "is CI green", "is the build passing", "why is the pipeline red", "the checks failed", "can I merge", "watch the PR", "fix the failing pipeline" - and right after a pull request is opened or pushed to, even if nobody asked. Also use it before answering any question about whether a pull request is ready, rather than guessing from memory.
---

# Monitoring the pipeline

The pipeline on GitHub reruns the ten quality gates on a clean machine, and its
result is the one that counts for merging. This skill watches it, tells the CTO
what happened in plain terms, and loops a failure back to be fixed in the same
way a failure on the development machine is.

Two ideas shape everything below.

**A pipeline failure on work that passed here means the two machines differ.**
The code passed every gate on the development machine before it was pushed. So
the interesting question is never just "what failed" but "why did it pass here
and fail there": another operating system, another version of a tool, a file
that exists only on this machine, an assumption about paths or order or time.
Finding that difference is the job. Making the red go away is not.

**The CTO decides; you report and fix.** The CTO has little time
and is not reading logs. They need to know in a few plain sentences what
happened and whether anything is needed from them. They alone merge.

## 1. Find the pull request

Use the number you were given. Otherwise ask GitHub for the current branch's:

    gh pr view --json number,title,url --jq '"\(.number) \(.title) \(.url)"'

If the branch has no pull request, say so and stop: there is nothing to watch.

## 2. Ask the script where the pipeline stands

    python3.12 devtool_kit/ci_status.py wait <number> --timeout 1500

It asks GitHub until the pipeline has finished on the pull request's latest
commit. Go by its exit code and nothing else. Your own memory of an earlier
run is not evidence: a push since then started a new run, and the earlier
result no longer applies.

| Exit code | Meaning | Next |
|---|---|---|
| 0 | Passed | Step 3 |
| 1 | Failed | Step 4 |
| 2 | Not finished in the time allowed | Tell the CTO how long you waited and offer to keep watching |
| 3 | GitHub could not be asked | Tell the CTO, with the message. Do not guess the state |

## 3. It passed

Run the merge check. It changes nothing; it only reports:

    python3.12 devtool_kit/merge_pr.py check <number>

Then report, using the layout in "How to report", and stop. Do not merge.
Merging is the CTO's decision, and the merge command is run only when the CTO
says to merge that pull request by number.

## 4. It failed: read what the pipeline printed

    python3.12 devtool_kit/ci_status.py failures <number>

This prints which gate failed, for which part, and that gate's own output. It
also saves the same summary under `.devtool_kit/ci/`. Work from this text. It
is what actually happened, which is often not what you would have predicted.

Before going further, check that the output belongs to the code. Compare what
the pipeline printed with the commit it says it ran: the test names and line
numbers, the number of tests, the tool versions against the lock file. If they
do not correspond, stop and report that first. It means the pipeline or the
watcher is looking at something other than this commit, and no change to the
feature can fix that; starting the fix loop would set it to work on a failure
that does not exist in the code. This is a fault in the pipeline or tooling,
so it goes to the CTO.

## 5. Decide where the cause lies

Read the failing output and find the file the fix belongs in. That decides
what happens next, so be deliberate about it.

**The feature's own code or tests** (`api/`, `mobile/`, `admin/`, `web/`,
`supabase/`). Go to step 6: the fix loop handles this.

**The tooling, the pipeline or the spec** (`devtool_kit/`, `.claude/`,
`.github/`, or the text of a spec). Stop here and bring it to the CTO. The fix
loop is deliberately not allowed to change these, because they are what
enforces the checks: a loop that could edit its own referee could make any
failure disappear. Say what the cause is and what you would change, and make
the change only when the CTO agrees.

A useful test when it is unclear: would the fix change what the product does,
or how the product is checked? The first is the feature; the second is tooling.
If you still cannot tell, say so and give the evidence for each reading.

Tell the CTO what you found before anything is fixed, using the layout below.

## 6. Loop it back to be fixed

Start the fix loop with the pull request, its spec and the base branch:

    Workflow: ci-fix-loop
    args: { "pr": <number>, "spec": "docs/specs/SPEC-NNN-name.md", "base": "main" }

Find the spec from the pull request's title or branch name, and check that the
file exists.

The loop then runs without you: a fixer finds and fixes the cause, the full
gates must pass here, the fix is reviewed by the reviewers the routing script
names, the pull request report is rebuilt, the branch is pushed, and the
pipeline is watched again. Up to five rounds. It records each pipeline failure
as a lesson, and it never merges.

Use the loop rather than fixing the code yourself. A fix made by hand skips the
local gates and the reviewers, which is how a second problem gets pushed while
fixing the first.

## 7. Report the outcome

When the loop returns, report again in the layout below: how many rounds it
took and the cause in one sentence if it passed; what still fails, what was
tried and where the blocked report is (`.devtool_kit/blocked/`) if it did not.

## How to report

Write for someone who is not reading the log. Lead with the state, in a word.
Name gates by what they check, not only by number. Keep the cause to the
difference between the two machines. Say what, if anything, the CTO needs to
do. Leave out tracebacks unless asked; quote at most the one line that shows
the failure.

When it passed:

    Pipeline: PASSED on pull request <n> (<title>), commit <short id>.
    All <k> checks passed on GitHub.
    Merge check: every condition holds. | Not yet: <which condition does not>.
    To merge, say "merge pull request <n>".

When it failed:

    Pipeline: FAILED on pull request <n> (<title>), commit <short id>.
    What failed: <gate, in plain words> for <part>.
    What it says: <one or two sentences; one quoted line at most>.
    Why it passed here and failed there: <the difference, or "not yet known">.
    Where the cause is: the feature's code | the tooling | the pipeline | the spec.
    Next: <"starting the fix loop" | "this needs your decision: ...">.

**Example**

    Pipeline: FAILED on pull request 1 (SPEC-001: API health endpoint), commit 549332f.
    What failed: the tests, and with them the coverage check, for the development tooling.
    What it says: one test of the tooling's own test runner could not find its
    temporary folder ("Start directory is not importable").
    Why it passed here and failed there: this machine runs Python 3.12.12 and
    GitHub's ran 3.12.3; the two differ in how the test library remembers a folder.
    Where the cause is: the tooling (devtool_kit/run_unittests.py), not the feature.
    Next: this needs your decision. I would stop the script relying on that
    behaviour and pin the pipeline to the same Python as this machine.

## What not to do, and why

- **Do not merge, approve, or push to main.** Those are the CTO's alone, and
  the guard refuses them anyway.
- **Do not make a check easier to pass.** No loosened or skipped test, no
  silenced finding, no code left out of coverage, no lowered floor. A check
  that was weakened to pass tells the CTO nothing the next time it is green.
- **Do not make the code behave differently when it detects the pipeline.**
  That hides the difference between the machines instead of removing it, and
  the two then drift further apart.
- **Do not simply run a failed pipeline again.** A run that fails once and
  passes on a second try still had a cause, and it will come back at a worse
  moment. If the evidence says the failure was GitHub's own (a download that
  timed out, a machine that never started), say so, show the evidence, and let
  the CTO decide whether to rerun.
