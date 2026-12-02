---
id: SPEC-007
title: Each agent is given the skills its job needs, and builders the rules for writing less code
size: mini
status: approved
requirements: none
no_requirement_reason: Improves how the development loop's agents build and review; it serves every requirement and belongs to none.
feature: none
areas: []
approval:
  approved_by: Tunjibanj
  approved_on: 2026-11-28
  fingerprint: sha256:6cfec779724155bf209ca8330e79640e9009221c433ed27dc21af7dad52d35db
  independent_review: not required
---

# SPEC-007: Each agent is given the skills its job needs, and builders the rules for writing less code

## 1. Summary
Guidance for the project's stack is installed as skills in `.claude/skills/`:
`karpathy-guidelines`, `fastapi`, `supabase`,
`supabase-postgres-best-practices` and `cloud-run-basics`. Today an agent
uses one only if it happens to load it. The CTO wants each agent given the
skills its job needs, without anyone naming them each time (design
decisions, section 55).

Skills are long, and whatever an agent is given it reads every time it
starts. So a short skill that a role always needs is preloaded with the
`skills` field of the agent's file. A long one, needed only for some work,
is named in the agent's instructions with the condition under which it reads
the skill's file; the agent then reads it with the file-reading tool it
already has. No agent is given a tool it does not have today.

Who gets what:
- Builders and fixers in the loop (`dev-loop.js` and `ci-fix-loop.js`):
  always `karpathy-guidelines`; `fastapi` before changing a file in `api/`;
  `supabase` and `supabase-postgres-best-practices` before changing a file in
  `supabase/`; `cloud-run-basics` before changing anything that concerns
  deployment to Cloud Run.
- The task reviewer: `karpathy-guidelines` preloaded, to judge whether a
  change does more than its task; `fastapi` when the change is in `api/`.
- The security reviewer: `supabase` when the change is in `supabase/`;
  `cloud-run-basics/references/iam-security.md` when it concerns deployment
  to Cloud Run. And when the change adds or upgrades a library, its report
  says that the dependency-risk audit should be run.
- The spec reviewer: `cloud-run-basics` when the spec concerns deployment to
  Cloud Run.
- The test and payments reviewers: none.

The builders' and fixers' rules also gain five rules for writing less code,
taken from ponytail (`DietrichGebert/ponytail`, MIT), where only builders and
fixers get them:
1. Use what already exists, in this order: this project's own code, the
   standard library or the platform, a library the project already depends
   on. Do not add a library for a few lines.
2. In a bug fix, find every place that uses the code being changed, and fix
   the cause once, in the shared code.
3. Code that is moved or merged keeps its error handling and its checks.
4. Never cut, to make the change smaller: checks on data from outside,
   error handling that prevents data loss, security, or accessibility.
5. A shortcut with a known limit gets a comment in the form
   `shortcut: <the limit>, <when to upgrade>`.

Where the Karpathy guidelines say to ask when something is unclear, a builder
or fixer stops: it reports the point in `could_not_do` and does not finish
the task, as its rules already require when the spec is wrong or impossible.
A builder does not ask and carry on, since a doubt reported by a builder that
finished would go unseen.

So that the stop reaches the CTO, the main loop is changed to do what the
pipeline fix loop already does (design decisions, section 55). Today, in
`dev-loop.js`, a builder that stops with a reason in `could_not_do` is
followed by another fix round, which may guess; and a fixer of the whole
change has its `could_not_do` ignored. Now, in both places, when a builder or
fixer did not finish and gave a reason, no further round is started: the work
stops as blocked, and the blocked report gives the reason in the builder's
own words. A builder that did not finish and gave no reason is treated as
today.

The two Trail of Bits audits installed on the CTO's machine are not given to
any agent: one is a workflow of several agents and the other needs the
network and a shell, and the reviewers only read.

## 5. Acceptance criteria
- AC-1: In `.claude/workflows/dev-loop.js` and `.claude/workflows/ci-fix-loop.js`, the rules given to a builder or fixer tell it, each in one list item that names both the file and its condition: to read `.claude/skills/karpathy-guidelines/SKILL.md` before writing code; to read `.claude/skills/fastapi/SKILL.md` before changing a file in `api/`; to read `.claude/skills/supabase/SKILL.md` and `.claude/skills/supabase-postgres-best-practices/SKILL.md` before changing a file in `supabase/`; and to read `.claude/skills/cloud-run-basics/SKILL.md` before changing anything that concerns deployment to Cloud Run. And in one list item: that where those guidelines say to ask, it stops, reports the point in `could_not_do` and does not report the work as done.
- AC-2: The same rules, in both scripts, hold the five rules of the Summary, in that order, each as one list item, the fifth giving the form `shortcut: <the limit>, <when to upgrade>`.
- AC-3: `.claude/agents/task-reviewer.md` has in its frontmatter `skills:` as a list holding exactly `karpathy-guidelines`, and its instructions tell it, in one list item, to read `.claude/skills/fastapi/SKILL.md` when the change is in `api/`.
- AC-4: `.claude/agents/security-reviewer.md` tells it, each in one list item that names both the file and its condition, to read `.claude/skills/supabase/SKILL.md` when the change is in `supabase/` and `.claude/skills/cloud-run-basics/references/iam-security.md` when it concerns deployment to Cloud Run; and to say in its report, when the change adds or upgrades a library, that the dependency-risk audit should be run.
- AC-5: `.claude/agents/spec-reviewer.md` tells it, in one list item, to read `.claude/skills/cloud-run-basics/SKILL.md` when the spec concerns deployment to Cloud Run.
- AC-6: No agent file's `tools:` line changes; only the task reviewer's file has a `skills:` field; `.claude/agents/test-reviewer.md` and `.claude/agents/payments-reviewer.md` name no path under `.claude/skills/`; and every skill file that AC-1 to AC-5 name exists.
- AC-7: In `.claude/workflows/dev-loop.js`, when a builder of a task, or a fixer of the whole change, reports that it did not finish and gives a reason in `could_not_do`, no further round is started for that task or for the whole change; the round is recorded as failed with a text that holds the reason in full; and the blocked report is written with that text. When it did not finish and gave no reason, the next round is started as before.

## 6. Test plan
| Criterion | Test | Kind |
|---|---|---|
| AC-1 | test_builders_are_told_which_skills_to_read | unit |
| AC-2 | test_builders_have_the_five_rules_for_less_code | unit |
| AC-3 | test_the_task_reviewer_preloads_the_guidelines | unit |
| AC-4 | test_the_security_reviewer_reads_the_skills_for_its_areas | unit |
| AC-5 | test_the_spec_reviewer_reads_cloud_run_for_deployment_specs | unit |
| AC-6 | test_no_agent_gains_a_tool_and_every_named_skill_exists | unit |
| AC-7 | test_a_builder_that_stops_with_a_reason_reaches_the_cto | unit |
