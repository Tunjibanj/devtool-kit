# devtool-kit

A spec-first development method for building software with AI coding agents
(Claude Code), and the checks that enforce it.

Agents write the code. Plain Python scripts, with no AI in them, decide what
passes. A human approves every spec and merges every pull request.

- **No code without an approved spec.** Every change starts as a spec with
  numbered acceptance criteria. The spec is checked, reviewed, and approved by
  a human. The approval is stamped with a fingerprint of the spec's text, so
  any later edit shows.
- **Tests prove the criteria.** Each test names the criterion it proves
  (`# proves: SPEC-012 AC-3`). A gate fails while any criterion of an approved
  spec has no passing test.
- **Ten gates decide.** The same script (`devtool_kit/run_gates.py`) runs on
  the developer's machine and in CI. The gates are formatting, types, secrets,
  security, dependencies, spec rules, tests, coverage, criteria, and a gap
  check over the code map.
- **Reviewers are routed by risk.** The files a change touches decide which
  read-only reviewer agents must see it: task, tests, security, payments.
- **Guards hold the line.** A Claude Code hook runs before every edit and
  shell command. It blocks changes to approvals and review records, pushes to
  main and merges.
- **Mistakes become checks.** Each failure is recorded as a lesson. Lessons
  are then promoted into a test, a guard, a reviewer rule or a written rule.

Python 3.12, standard library only, MIT licensed.

## How it fits together

![Workflow](docs/workflow.svg)

The diagram's source is in [`docs/workflow.mmd`](docs/workflow.mmd).

1. **Spec.** The `write-spec` skill drafts a spec in `docs/specs/`.
   `check_spec.py` checks its form, and the `spec-reviewer` agent reviews it.
   An optional second model reviews it as well (`independent_review.py`).
   A human runs `approve_spec.py`.
2. **Build.** The `dev-loop` workflow plans the tasks. For each task it
   writes tests first, builds, runs the fast gates and calls the routed
   reviewers. It allows up to five fix rounds. A task that still fails is
   blocked: it is written up, and nothing is pushed.
3. **Pull request.** The full gates run fresh, then the whole change is
   reviewed. `pr_report.py` writes the PR body from the saved evidence.
4. **Pipeline.** CI runs the same gates on a clean machine. `ci-fix-loop`
   reads any failure and fixes it, for up to five rounds.
5. **Merge.** A human merges, after `merge_pr.py` has checked that every
   condition holds. The loop never merges.

What each script does is in [`devtool_kit/README.md`](devtool_kit/README.md).

## Using it in your project

The kit is generic. **You bring
your own context and stack.** The scripts work as they are. The reviewer
agents and the rules need to be told about your project. Work through the
list below before your first spec.

| What | Where | What to do |
|---|---|---|
| Project description and rules | `CLAUDE.md` | Replace the opening paragraph with what your project is. Keep or adjust the rules. |
| Parts of the codebase | `devtool_kit/gates.toml` | The example parts are `api/`, `mobile/`, `admin/`, `web/` and `supabase/`. Rename them to your folders and set the commands each gate runs for each part. |
| Risky areas | `devtool_kit/routing.toml` | Path patterns that send a change to the security or payments reviewer, and that require a Full spec. Rewrite them for your layout. |
| Reviewer agents | `.claude/agents/*.md` | Each agent's "The rules of this system" section holds example rules. Replace them with your own architecture and domain rules. The agents read the project description from `CLAUDE.md`. Delete `payments-reviewer.md` if you take no money, and remove its rule from `routing.toml`. |
| Background documents | `docs/requirements/`, `docs/architecture/design-decisions.md`, `docs/program/findings-register.md` | The agents and `write-spec` read these if they exist. Write your own, or remove the references. |
| Stack skills | `.claude/skills/` | The loops and agents suggest skills for FastAPI, Supabase, Postgres and Cloud Run, and read them only if they are installed. Install the skills for your own stack, and change the paths in `dev-loop.js`, `ci-fix-loop.js` and the agents. |
| Time zone | `.github/dependabot.yml` and the agents' time rules | `Europe/Berlin` is an example. Use your own. |
| Lessons | `docs/lessons.md` | Starts empty. Add lessons with `devtool_kit/lessons.py`. The "Rules from lessons" in the agents are examples of promoted lessons; keep, change or remove them. |
| Traffic history | `.github/workflows/traffic.yml` | Optional. Saves the repository's views, clones and referrers daily to a `traffic` branch, past GitHub's 14 days. It needs a `TRAFFIC_TOKEN` secret (see the file); delete the file if you don't want it. |
| Approver | `devtool_kit/approve_spec.py`, `merge_pr.py` | Both ask for confirmation on every run. Decide who in your team runs them. |

Then:

```sh
python3.12 devtool_kit/run_unittests.py   # the kit's own tests
python3.12 devtool_kit/status.py          # where the work stands
python3.12 devtool_kit/run_gates.py full  # all ten gates
```

The gates need these tools on the path: ruff, mypy, gitleaks, semgrep,
osv-scanner and graphify. The versions are pinned in
`.github/workflows/ci.yml`.

## Examples

[`docs/examples/specs/`](docs/examples/specs/) holds six specs that built
parts of this kit. They show the format and the level of detail. They are
examples only: the checks do not run on them, and their approval records
stay with the original project.

## Credits

The coding guidelines in `.claude/skills/karpathy-guidelines/` come from
forrestchang/andrej-karpathy-skills (MIT). See their `NOTICE.md`.

## License

MIT. See [LICENSE](LICENSE).
