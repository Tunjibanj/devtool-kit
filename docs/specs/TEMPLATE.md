---
id: SPEC-000
title: Short name of the change
size: full | standard | mini
status: draft
requirements: [FR7]        # requirement ids from the technical requirements, or the word none
# no_requirement_reason:   # add this line, with the reason, only when requirements is none
feature: Name of the feature in the development plan, or "none"
areas: []                  # payments, sign-in, permissions, personal-data, database-rules, uploads
approval:                  # written by the approval command only; never edited by hand
  approved_by:
  approved_on:
  fingerprint:
  independent_review:
---

# SPEC-000: Short name of the change

## 1. Summary
What changes and why, in two to five sentences. Who benefits.

## 2. Out of scope
What this spec deliberately does not do.

## 3. Behaviour
What the user or system does, step by step. One numbered list per flow.

## 4. What can go wrong
Each failure, and what the user sees and the system does. Include: bad input,
no permission, the same request sent twice, an outside service being down.

## 5. Acceptance criteria
Each one is a statement that a test can prove true or false.
- AC-1:
- AC-2:

## 6. Test plan
For each acceptance criterion, the kind of test that proves it.
| Criterion | Test | Kind |
|---|---|---|
| AC-1 | | unit / API / database rule / screen |

## 7. Open questions
Any question here blocks approval. Write "None" when there are none.

<!-- FULL SIZE ONLY: sections 8 and 9 -->

## 8. States and transitions
Every state the thing can be in, what moves it from one to another, and who is
allowed to cause each move. Moves that must never happen are listed too.

## 9. Abuse and privacy
How someone could misuse this, and what stops them. Which personal data is
read, stored or shown, to whom, and for how long.
