# Project

Replace this paragraph with one or two lines on what the project is. The
rules below are the development method that devtool_kit enforces.

## How work is done here

These rules hold in every session, whatever the request is worded like. "Build
me feature X" is a request to start at step 1, not to start writing code.

1. **A spec first.** Every change to code, configuration or tooling needs an
   approved spec in `docs/specs/`. Write or change one with the `write-spec`
   skill. No code is written, not even a first version, before the CTO has
   approved the spec.
2. **Only the CTO approves.** Run `devtool_kit/approve_spec.py` only when the
   CTO names the spec to approve. Never write to a spec's status or approval
   block, to a review record, or to anything under `.devtool_kit/`.
3. **Build with the loop.** An approved spec is built by the `dev-loop`
   workflow: tests first, the gates, the reviewers, then a pull request.
4. **The gates decide.** `python3.12 devtool_kit/run_gates.py full` must pass.
   Never weaken a gate, a test, the coverage floor or a quality setting, and
   never add a comment that silences a check. If a check is wrong, say so and
   stop.
5. **Never merge, never push to main.** The CTO merges, on GitHub.
6. **Stop at a fork and ask.** When there is a simple way and an elaborate
   way, or when an agreed plan turns out to be blocked, put the choice to the
   CTO before doing anything. Match the effort to the risk.

Decisions already taken are in `docs/architecture/design-decisions.md`. Read
the sections that bear on the work before proposing something that departs
from them. The tooling is described in `devtool_kit/README.md`.

## Lessons
Open lessons from reviews and from past mistakes are in `docs/lessons.md`. Read
the ones that apply before working on sign-in, payments or personal
data. The full council reviews are in `docs/reviews/`.

## Coding guidelines

These hold in every session, for all code. They are the Karpathy guidelines
(`.claude/skills/karpathy-guidelines/`, MIT), copied here at the CTO's
direction so that no session works without them. Where they say to ask, the
rules above come first: stop and put the question to the CTO.

### 1. Think Before Coding

**Don't assume. Don't hide confusion. Surface tradeoffs.**

Before implementing:
- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them - don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.

### 2. Simplicity First

**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.

Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

### 3. Surgical Changes

**Touch only what you must. Clean up only your own mess.**

When editing existing code:
- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it - don't delete it.

When your changes create orphans:
- Remove imports/variables/functions that YOUR changes made unused.
- Don't remove pre-existing dead code unless asked.

The test: Every changed line should trace directly to the user's request.

### 4. Goal-Driven Execution

**Define success criteria. Loop until verified.**

Transform tasks into verifiable goals:
- "Add validation" → "Write tests for invalid inputs, then make them pass"
- "Fix the bug" → "Write a test that reproduces it, then make it pass"
- "Refactor X" → "Ensure tests pass before and after"

For multi-step tasks, state a brief plan:
```
1. [Step] → verify: [check]
2. [Step] → verify: [check]
3. [Step] → verify: [check]
```

Strong success criteria let you loop independently. Weak criteria ("make it work") require constant clarification.
