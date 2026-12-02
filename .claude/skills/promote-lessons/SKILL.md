---
name: promote-lessons
description: Go through the open lessons in docs/lessons.md with the CTO and turn each into a check, a guard, a reviewer instruction or a written rule, or dismiss it. Use at the end of each feature, at the monthly clean-up, and at once for a lesson from a bug found after merging or one touching payments or personal data.
---

# Promoting lessons

A lesson is something that went wrong once. Left as a note, it will go wrong
again. Your job is to propose, for each open lesson, the strongest thing that
would have stopped it, and to let the CTO decide.

## 1. List them

Run `python3.12 devtool_kit/lessons.py list` and read `docs/lessons.md`. Group
lessons that are the same problem seen in different places; several must-fix
findings of one kind are one lesson, and the repetition is itself evidence.

## 2. For each lesson, propose the strongest form that fits

Try these in order and stop at the first that works:

1. A test or an automated check. Could a test, a gate, a gap check or a
   scanner rule have caught it? This is always preferred: it cannot be
   forgotten and costs no instruction lines.
2. A guard. Could `devtool_kit/guards.py` have refused the action?
3. A reviewer instruction. Is it a judgement a reviewer agent should make
   every time? Then it is one sentence in that agent's file.
4. A rule for one area of the code, in `.claude/rules/`, ending with the
   lesson's number, for example `(L-007)`.
5. A line in the general instructions in `CLAUDE.md`, under "Rules from
   lessons", ending with the lesson's number. The last resort.

Or dismiss it: a one-off, already covered, or no longer true.

Present one lesson at a time: what happened, where, how often, your proposed
form and the exact change. Wait for the CTO to approve, change or dismiss it
before the next one.

## 3. Make each approved promotion a spec

A promotion changes the tooling, so it follows the rules for any change: a
Mini spec (use the `write-spec` skill), through the loop, merged by the CTO.
Several small promotions may share the small-changes branch. Do not edit the
tooling directly.

## 4. Close the lesson

When the change is merged, or the CTO dismisses the lesson:

    python3.12 devtool_kit/lessons.py close L-007 --as promoted --note "<what it became>"

## Keeping the instructions short

`python3.12 devtool_kit/check_line_limits.py` enforces 250 lines for
`CLAUDE.md` and 40 for each area rule file. If a promotion would exceed a
limit, something must leave first: propose what. A written rule that keeps
being broken has failed as a rule: propose turning it into a check and
deleting the text. At the monthly clean-up, propose removing every written
rule that a check now covers or that no longer applies.
