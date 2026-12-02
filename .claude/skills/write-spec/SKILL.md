---
name: write-spec
description: Write or revise a spec in docs/specs/. Use whenever a feature, fix, tooling change or any other change needs a spec, before any code or configuration is written, and whenever an existing spec must change.
---

# Writing a spec

Every change to code, configuration or tooling needs an approved spec. The
spec is the only description the builder gets and the source of the tests, so
anything left vague here is decided later by whoever builds it, without the
CTO. Your job is to get those decisions made now, by the CTO.

Writing and reviewing a spec has to get faster and cheaper as the project
goes on, not slower. Three rules keep it that way, and they come before the
steps:

**Match the effort to the risk.** A settings file, a wording change or a
small tooling change is a Mini spec: a few lines, one quick review, no second
model. An ordinary feature is one draft, one review and one round of fixes.
Only money, sign-in, permissions, personal data and anything that changes
what can reach main without review gets the full treatment. Giving small
work the full treatment is a fault, not thoroughness.

**Stop at a fork and ask.** When there is a simple way and an elaborate way
to do something, do not choose. Put both to the CTO in two or three lines
each, with what each costs to build and to maintain, and wait. The elaborate
way is rarely what was asked for.

**No code before approval.** Nothing is built, not even a first version,
until the spec is approved. A spec that changes after code exists costs a
rebuild; one that changes before costs a paragraph.

## 1. Read first

Before asking anything, read:

- the requirement(s) concerned in `docs/requirements/technical-requirements-mvp.md`
- `docs/architecture/design-decisions.md`
- `docs/program/findings-register.md`
- `docs/lessons.md`, if it exists
- specs in `docs/specs/` covering neighbouring behaviour
- the real files the spec will describe, so that its examples match them

Do not ask the CTO a question these documents already answer.

List every place where what you are about to write departs from a decision
already taken. Each one is a question for the CTO before you draft, never
something to be discovered in review.

## 2. Decide the size

- Full: the change touches payments, sign-in, permissions, personal data,
  database rules or uploads.
- Mini: wording, styling, tooling or a small fix that changes no behaviour a
  user could notice and touches none of the areas above.
- Standard: everything else.

If you are unsure between two sizes, choose the larger.

## 3. Settle the content with the CTO

Use the superpowers brainstorming skill for the conversation: one question
at a time, options with a recommendation, plain language. Follow these in
place of its closing steps: the spec goes in `docs/specs/` in our template,
nothing is committed unless the CTO asks, and you do not move on to planning.

Cover, at least: what the user does and sees; what is out of scope; each way
it can fail (bad input, someone acting on what is not theirs, the same
request twice, two people at once, an outside service down, the clock change,
an action arriving after the state has changed); and for Full specs the
states, who may cause each move, misuse, and personal data.

Do not fill a gap with an assumption. What cannot be settled goes under Open
questions, which blocks approval until it is answered.

## 4. Write it

Copy `docs/specs/TEMPLATE.md` to `docs/specs/SPEC-NNN-short-name.md`, using
the next free number. Delete the sections the size does not need.

Leave `status: draft` and the approval block empty. You never write to them.

Before any review, check the draft yourself against what reviews have found
most often. Each of these was paid for at least once:

- Every sentence that says what the system does has an acceptance criterion.
  Behaviour with no criterion is built untested.
- Each criterion is a statement a test can prove true or false, and names
  exact values where it says "exactly" or "equal".
- It contradicts no decision already taken, and where it replaces one it says
  so and cites the CTO's decision.
- It judges things from the thing itself, never from a description of it
  that someone else can write: a title, a comment, a name, a label.
- Where it sets a rule, it says what is allowed and refuses everything else.
  A list of forbidden cases always has a case missing.
- Its examples match the real files.
- It is the size its risk calls for, and no larger.
- For a check the spec adds: it says who is able to write what the check relies on, and in which files a mark counts. The change being judged cannot write its own evidence. (L-011, L-015)
- For anything the spec reuses, skips or stops doing: it says what makes an earlier result valid, what that result is tied to and how it stops being used; when a safeguard finds a failure, what it cancels and who is told; and it lists everything else the skipped step did, with a criterion for each duty. (L-009, L-010, L-012, L-013, L-014)
- For anything an agent carries from one step to the next: each answer has its own name and is small, and the bulk goes in a file. (L-016, L-017)

## 5. Check and review

Reviews cost time and tokens, so they are spent in proportion to the risk,
and they stop.

1. Run `python3.12 devtool_kit/check_spec.py --for-approval <path>` and fix
   what it reports.
2. Run the `spec-reviewer` agent on the spec. Save its report, exactly as it
   gave it, to a file in the scratchpad and record it:
   `python3.12 devtool_kit/review_records.py add <path> --report-file <file>`.
   Record every report, including a NOT READY one. Never write or alter a
   report yourself.
3. Fix each must-fix finding. If a fix needs a decision, ask the CTO. For each
   must-fix, record a lesson, so that the next spec starts ahead of this one:
   `python3.12 devtool_kit/lessons.py add --event spec-review --where "<spec>, section N" --title "<the kind of mistake>" --what "<what was wrong>"`.
4. Review a second time only if the first found a must-fix, and ask the
   reviewer to look at what changed, not to read the whole spec afresh.
5. **Two rounds at most.** If the second round still finds a must-fix, stop
   and take the spec to the CTO with what remains. Do not start a third.
6. For a Full or Standard spec, and only once the spec reviewer says READY,
   run the independent review by the second model, once:
   `python3.12 devtool_kit/independent_review.py spec <path>`. Its findings do
   not block by themselves: judge each against the requirements and
   decisions, fix those that are real, and tell the CTO which you set aside
   and why. A Mini spec is not sent to the second model.

Any edit to the spec changes its fingerprint, so reviews of the earlier text
no longer count for approval. Finish editing before the final review.

If the reviews keep finding more, the spec is probably too big or is solving
a harder problem than was asked. Say so to the CTO and offer the simpler way.

## 6. Present it and stop

Tell the CTO: what the spec does in two or three sentences; what is out of
scope; the size and why; the script result, the spec reviewer's verdict and
the independent review's verdict (or that it was not done, and why); and
anything a reviewer raised that you did not change, with your reason.

Then stop. You do not approve specs. Run the approval command only when the
CTO tells you to approve that spec by name. Use
`--without-independent-review` only when the CTO says, for that spec, to
approve without it.

## Changing an approved spec

Any edit breaks the fingerprint, so the spec must go through steps 5 and 6
and be approved again. Say so before you edit.
