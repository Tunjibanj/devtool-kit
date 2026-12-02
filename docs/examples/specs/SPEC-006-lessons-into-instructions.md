---
id: SPEC-006
title: The open lessons become standing instructions
size: mini
status: approved
requirements: none
no_requirement_reason: Applies lessons already learned to the development method; it serves every requirement and belongs to none.
feature: none
areas: []
approval:
  approved_by: Tunjibanj
  approved_on: 2026-11-28
  fingerprint: sha256:d0d1f68ec97a0e48b7f6044f3db6e8df55eb16527f4946203aeb31a522bbeb2b
  independent_review: not required
---

# SPEC-006: The open lessons become standing instructions

## 1. Summary
Sixteen lessons are open in `docs/lessons.md` and one has ever been applied.
Left as notes they are paid for again. This spec applies them once, in the
cheapest form that works: each becomes one line in the instructions of the
one role that needs it, so that role always sees it without reading the
lessons file. The CTO decided this (design decisions, section 52).

The sixteen lessons become eleven rules, in five files. Each rule is one list
item, written on a single line of the file that is not wrapped and begins
with "- ", and it ends with the number of the lesson or lessons it comes
from. In the four reviewer files the
rules stand under a heading of their own, `## Rules from lessons`, placed
just before the heading `## Your report`. In the spec-writing skill they are
added to the end of the list that follows "Before any review, check the draft
yourself".

Two lessons, L-016 and L-017, about answers carried by an agent, are already
enforced inside the loop by `devtool_kit/loop_step.py` and its tests since
SPEC-005. They still get one rule in the spec-writing checklist, because a
later spec could make the same mistake somewhere that script does not reach.

The rules are short on purpose, and the section must stay short: a rule that
a check comes to cover everywhere it applies is to be deleted. Closing the lessons in
`docs/lessons.md` is record-keeping done after this change is merged, and is
not part of the build.

## 5. Acceptance criteria
- AC-1: The list in `.claude/skills/write-spec/SKILL.md` that follows "Before any review, check the draft yourself" ends with these three items, in this order and worded exactly so: "For a check the spec adds: it says who is able to write what the check relies on, and in which files a mark counts. The change being judged cannot write its own evidence. (L-011, L-015)"; "For anything the spec reuses, skips or stops doing: it says what makes an earlier result valid, what that result is tied to and how it stops being used; when a safeguard finds a failure, what it cancels and who is told; and it lists everything else the skipped step did, with a criterion for each duty. (L-009, L-010, L-012, L-013, L-014)"; "For anything an agent carries from one step to the next: each answer has its own name and is small, and the bulk goes in a file. (L-016, L-017)".
- AC-2: `.claude/agents/spec-reviewer.md` has the section `## Rules from lessons` with exactly these two rules: "In a spec that adds a check, reuses a result or removes a step, look for evidence the judged change could write itself, a file the check reads that nothing covers, a safeguard that finds a failure and cancels nothing or tells nobody, and a duty of the removed step left unstated. (L-009, L-010, L-011, L-012, L-013, L-014, L-015)" and "Check every numeric target against the others: a recovery target, an availability target and a restore time must be able to hold together. (L-005)".
- AC-3: `.claude/agents/test-reviewer.md` has the section `## Rules from lessons` with exactly this rule: "A test of a rule must show what is allowed and that everything else is refused. A test that only lists forbidden cases is a must-fix. (L-008)".
- AC-4: `.claude/agents/security-reviewer.md` has the section `## Rules from lessons` with exactly these two rules: "The API is not the only door: the database's own endpoints stay reachable by any client. Access rules must be tested by calling the database directly, not only through the API. (L-001)" and "A database's hosting region does not prove where data is processed. Before personal data goes to any vendor, its data flow and residency must be stated. (L-002)".
- AC-5: `.claude/agents/payments-reviewer.md` has the section `## Rules from lessons` with exactly these two rules: "Money needs its states, who may cause each move, and its failure cases written down: idempotency keys, reconciliation against the payment provider, and a money record that is only added to. (L-003)"; and "A recurring schedule is local time; a scheduled moment is an exact moment in UTC. Look for a test across the clock change. (L-004)".
- AC-6: In each of the four reviewer files the section `## Rules from lessons` stands directly before `## Your report` and holds no more than eight rules; in those files and in the skill each rule named in AC-1 to AC-5 is one list item on a single line that begins with "- " and ends with one or more lesson numbers in brackets, such as "(L-003)".

## 6. Test plan
| Criterion | Test | Kind |
|---|---|---|
| AC-1 | test_the_spec_checklist_ends_with_the_three_lesson_items | unit |
| AC-2 | test_the_spec_reviewer_has_its_two_lesson_rules | unit |
| AC-3 | test_the_test_reviewer_has_its_lesson_rule | unit |
| AC-4 | test_the_security_reviewer_has_its_two_lesson_rules | unit |
| AC-5 | test_the_payments_reviewer_has_its_two_lesson_rules | unit |
| AC-6 | test_lesson_rules_sit_before_the_report_and_stay_short | unit |
