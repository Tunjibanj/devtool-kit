---
id: SPEC-002
title: Routine library updates
size: mini
status: approved
requirements: none
no_requirement_reason: Keeps the libraries the product depends on current and free of known holes; it serves every requirement and belongs to none.
feature: none
areas: []
approval:
  approved_by: Tunjibanj
  approved_on: 2026-11-27
  fingerprint: sha256:3fa3eb7bd8a76dc299355c07b33703b4201cff4a3d48bfad9e139fb131a4aaa9
  independent_review: not required
---

# SPEC-002: Routine library updates

## 1. Summary
GitHub's update service (Dependabot) proposes library updates as pull
requests, and this is the one standing spec that covers them: a routine
update needs no spec of its own (design decisions, sections 13 and 42).

What this spec sets up is small: a settings file telling GitHub what to watch,
and a check that GitHub's two security settings stay switched on.

How an update is handled. The pipeline runs on it like any pull request. The
CTO looks at it and merges it on GitHub when the pipeline is green. Nothing is
merged automatically, and no agent merges an update. The merge command is not
used for updates, because it requires the development loop's report, which an
update cannot have.

What is routine, and so covered by this spec: a patch or minor update of a
library or of a pipeline action, with the pipeline green. What is not, and
needs a spec of its own: a major version jump (for something still at
version 0, a change in the second number counts as major), and any update on
which the pipeline fails. The API's check tools (ruff, mypy, pytest,
pytest-cov, coverage) are not proposed for update; they are changed
deliberately, as tooling.

The settings: the API's Python libraries and the pipeline's actions are
checked weekly, on Monday, Berlin time. A new version is proposed only
after it has been published for 7 days. The week's patch updates of each
source come in one pull request; every other update comes alone. Security
fixes are separate: with GitHub's alerts and security updates switched on,
GitHub proposes a fix as soon as one exists, without waiting.

## 5. Acceptance criteria
- AC-1: `.github/dependabot.yml` watches exactly two sources, the `uv` libraries in `/api` and the GitHub Actions in `/`, each weekly on Monday in the Europe/Berlin time zone, each with a limit of 10 open pull requests and a wait of 7 days.
- AC-2: In `.github/dependabot.yml` each source has exactly one group, and each group takes patch updates only.
- AC-3: In `.github/dependabot.yml` the libraries' source ignores exactly ruff, mypy, pytest, pytest-cov and coverage.
- AC-4: `devtool_kit/check_github_settings.py` exits with success when GitHub reports alerts for vulnerable libraries and security updates both on, and with failure when alerts are off, when security updates are off or paused, and when GitHub's answer cannot be read.

## 6. Test plan
| Criterion | Test | Kind |
|---|---|---|
| AC-1 | test_update_settings_watch_two_sources_weekly_with_a_wait | unit |
| AC-2 | test_update_settings_group_only_patch_updates | unit |
| AC-3 | test_update_settings_leave_out_the_check_tools | unit |
| AC-4 | test_security_settings_check_fails_when_either_is_off | unit |
