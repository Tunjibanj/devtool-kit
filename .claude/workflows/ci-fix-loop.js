export const meta = {
  name: 'ci-fix-loop',
  description: 'Watch the pipeline for a pull request; when it fails, read what failed, fix it, check it locally, push, and watch again. Up to five fix rounds. Never merges.',
  whenToUse: 'After a pull request is open. Arguments: { pr: 12, spec: "docs/specs/SPEC-001-name.md", base: "main" }',
  phases: [
    { title: 'Watch', detail: 'wait for the pipeline on the latest commit' },
    { title: 'Diagnose', detail: 'read what the failed run printed' },
    { title: 'Fix', detail: 'fix the cause, then the full gates locally' },
    { title: 'Review', detail: 'the final review of the whole change, as in the development loop' },
    { title: 'Push', detail: 'update the report and push the branch' },
  ],
}

// ---------------------------------------------------------------------------
// The fixed parts. An agent cannot change any of these.
// ---------------------------------------------------------------------------

const MAX_FIX_ROUNDS = 5
const SAME_APPROACH_ROUNDS = 3
const WAIT_SECONDS = 1500
const REVIEWERS = ['task-reviewer', 'security-reviewer', 'payments-reviewer', 'test-reviewer']
const PY = 'python3.12 devtool_kit/'
// A report is written to a file through a shell heredoc that ends at a line reading REPORT.
// A report holding that line would end it early and the rest would run as commands.
const heredoc = text => String(text).split('\n').map(l => (l.trim() === 'REPORT' ? `> ${l}` : l)).join('\n')

// A model for each role (SPEC-004). Reviewer agents name their own model in .claude/agents/.
const MODELS = { plan: 'opus', build: 'sonnet', fix: 'sonnet', fixFromRoundFour: 'opus', routine: 'haiku' }
const fixModel = round => (round > SAME_APPROACH_ROUNDS ? MODELS.fixFromRoundFour : MODELS.fix)
const SIZES = ['mini', 'standard', 'full']

const pr = args && args.pr
const spec = args && args.spec
const base = (args && args.base) || 'main'
if (!pr || !spec) {
  return { status: 'refused', reason: 'pass { pr: <number>, spec: "docs/specs/SPEC-...md" }' }
}
const specId = (spec.match(/SPEC-\d{3}/) || ['SPEC-000'])[0]

const RUN_SCHEMA = {
  type: 'object',
  properties: {
    exit_code: { type: 'integer', description: 'the number on the last line of the output; the script reads that line itself' },
    output: { type: 'string', description: 'the last 200 lines the command printed, unedited' },
  },
  required: ['exit_code', 'output'],
}
const FIX_SCHEMA = {
  type: 'object',
  properties: {
    done: { type: 'boolean', description: 'true only if the fix is committed and you ran the tests' },
    cause: { type: 'string', description: 'why it passed on the development machine and failed in the pipeline' },
    summary: { type: 'string', description: 'what you changed, in two or three sentences' },
    could_not_do: { type: 'string', description: 'anything you could not do or are not allowed to change; empty if none' },
  },
  required: ['done', 'cause', 'summary', 'could_not_do'],
}
const REVIEW_SCHEMA = {
  type: 'object',
  properties: {
    verdict: { type: 'string', enum: ['PASS', 'MUST FIX'] },
    report: { type: 'string', description: 'your full report, in the layout your instructions give' },
  },
  required: ['verdict', 'report'],
}

const EXIT_MARK = 'LOOP_EXIT_CODE'
const LOOP = 'ci-fix-loop'
const UNKNOWN_CODE = 3       // the exit code given when a result could not be read
const RESULT_MARK = 'LOOP_STEP_RESULT='
const usedIds = new Set()
const slug = text => String(text).toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40)

// The id of one request: the spec, the loop script, the step, the round and the attempt, such as
// SPEC-005-dev-loop-start-review-2-1. A second attempt is a new request with a new id. If a command
// is asked for twice with the same step name in one round, a number is added: no id is used twice.
function requestId(step, round, attempt) {
  const base = `${specId}-${LOOP}-${step}-${round}-${attempt}`
  let id = base
  let n = 1
  while (usedIds.has(id)) {
    n += 1
    id = `${base}-x${n}`
  }
  usedIds.add(id)
  return id
}

// One request to an agent to run one command. The command may be given as a function of the id.
// The result is the last line that carries this request's own id, wherever it stands in the report.
async function attemptOnce(command, label, phaseName, opts, attempt) {
  const id = requestId(opts.step || slug(label), opts.round || 0, attempt)
  const text = typeof command === 'function' ? command(id) : command
  const result = await agent(
    // An agent can act or stop; it cannot wait. So a script does the waiting (loop_command.py):
    // command 1 starts the work and returns, command 2 does not return until the work has ended.
    `Run the two shell commands below from the repository root, in the foreground, one after the other and ` +
    `exactly as written. Report what command 2 printed.\n` +
    `- Command 1 starts the work and returns at once. Run it once only, never a second time.\n` +
    `- Command 2 waits for the work to end. Give the Bash tool its longest time limit for it (timeout 600000). ` +
    `When the work has ended, the last line it prints is "${EXIT_MARK}[${id}]=" followed by a number. ` +
    `If its last line is "LOOP_STILL_RUNNING[${id}]" instead, the work has not ended yet: run command 2 again, ` +
    `as many times as it takes. Do not report until command 2 has printed the "${EXIT_MARK}[${id}]=" line.\n` +
    `- Put what that last run of command 2 printed, unedited and ending with that line, in "output".\n` +
    `- Do not run anything else, do not fix anything, do not interpret the result.\n\n` +
    `Command 1:\n${PY}loop_command.py start --id ${id} <<'LOOP_COMMAND_END_${id}'\n\n` +
    `( ${text}\n); echo "${EXIT_MARK}[${id}]=$?"\n` +
    `LOOP_COMMAND_END_${id}\n\n` +
    `Command 2:\n${PY}loop_command.py wait --id ${id}`,
    { label: attempt === 1 ? label : `${label} (again)`, phase: phaseName, schema: RUN_SCHEMA, effort: 'low', model: MODELS.routine },
  )
  const output = (result && result.output) || ''
  const lines = output.split('\n')
  const mark = `${EXIT_MARK}[${id}]=`
  let at = -1
  for (let i = 0; i < lines.length; i++) {
    if (lines[i].startsWith(mark) && /^\d+[ \t\r]*$/.test(lines[i].slice(mark.length))) at = i
  }
  if (at < 0) return { id, output, ended: null }
  // Only what the command printed is kept. The result line, and anything the agent said after it,
  // are taken off: callers read the last line of the output as their answer (a commit, a branch),
  // and a remark such as "All done." must never be read as one.
  return { id, output: lines.slice(0, at).join('\n'), ended: Number(lines[at].slice(mark.length)) }
}

// Run one command and report how it ended.
//
// Pass or fail is the command's own exit code. The command ends with a line that carries the id of
// this request, and this script reads that line: it is never what the agent says the result was.
// A line a command prints itself cannot carry the id, so it is never taken for the result.
//
// The command is given all the time it needs. The loop sets no limit: each gate has its own in
// devtool_kit/gates.toml, which is where such a number belongs and can be raised as the project
// grows. A limit here once cut the gates off and was reported as a failure, which sent five
// fixers after code that was sound.
//
// If the result line cannot be read, the command is tried once more, with a new id; after that the
// answer is "could not tell" (unknown), which is not the same as "failed". Where running the
// command again would cost money or act on GitHub, opts.once asks for a single attempt.
async function run(command, label, phaseName, opts = {}) {
  for (const attempt of opts.once ? [1] : [1, 2]) {
    const done = await attemptOnce(command, label, phaseName, opts, attempt)
    if (done.ended !== null) return { exit_code: done.ended, output: done.output, unknown: false }
  }
  return { exit_code: UNKNOWN_CODE, output: 'the result of the command could not be read', unknown: true }
}

// The sheet a step prints is accepted only if it is valid JSON, carries the id and the step that were
// asked for, and holds exactly the jobs expected, each with a whole-number exit code.
function readSheet(output, id, step, expected) {
  const lines = output.split('\n').filter(line => line.startsWith(RESULT_MARK))
  if (!lines.length) return null
  let sheet
  try {
    sheet = JSON.parse(lines[lines.length - 1].slice(RESULT_MARK.length))
  } catch (error) {
    return null
  }
  const isObject = value => value !== null && typeof value === 'object' && !Array.isArray(value)
  if (!isObject(sheet) || sheet.id !== id || sheet.step !== step || !isObject(sheet.jobs)) return null
  const names = Object.keys(sheet.jobs)
  if (names.length !== expected.length || !expected.every(name => Object.hasOwn(sheet.jobs, name))) return null
  const jobs = {}
  for (const name of names) {
    const job = sheet.jobs[name]
    if (!isObject(job) || !Number.isInteger(job.exit_code)) return null
    jobs[name] = { exit_code: job.exit_code, value: typeof job.value === 'string' ? job.value : '' }
  }
  return { jobs, details: typeof sheet.details === 'string' ? sheet.details : '' }
}

// Run one step: the jobs that always go together, run by one script in one command (devtool_kit/loop_step.py).
// An unreadable sheet is never a pass: it is tried once more, with a new id, then given up as "unreadable".
// opts.once is for the two steps that must not run twice.
async function runStep(step, round, expected, command, phaseName, opts = {}) {
  const attempts = opts.once ? [1] : [1, 2]
  const label = round ? `${step} (round ${round})` : step
  for (const attempt of attempts) {
    const done = await attemptOnce(command, label, phaseName, { step, round }, attempt)
    if (done.ended === 0) {
      const sheet = readSheet(done.output, done.id, step, expected)
      if (sheet) return { unreadable: false, ...sheet }
    }
  }
  return {
    unreadable: true,
    jobs: {},
    details: '',
    reason: `the result of the step "${step}" could not be read${attempts.length > 1 ? ', twice' : ''}`,
  }
}

// Whether the builder may change the development tooling. It follows the guard's own
// setting in devtool_kit/guards.toml, so there is one switch: while the CTO has set
// tooling_changes to "allow" (the tooling is still being built) a spec about the tooling
// can be built by the loop; once it is set back to "ask", the builder may not touch it.
// Anything but a clear "allow" counts as closed.
let toolingOpen = false
const TOOLING_CLOSED = 'You may not change devtool_kit/, .claude/ or .github/.'
const TOOLING_OPEN = 'You may change devtool_kit/, .claude/ and .github/ only where the spec itself calls for it, ' +
  'and never to make a check, a gate, a guard, a reviewer or a test easier to pass.'
const toolingRule = () => (toolingOpen ? TOOLING_OPEN : TOOLING_CLOSED)

const fixRules = () => `
Rules for this work:
- The spec is ${spec}. The code must still do what it says, and nothing it does not say.
- The pipeline runs the same gates as the development machine, on Linux. Something passed here and
  failed there. Find out why before you change anything: a different operating system, a different
  version of a tool, a file that exists only on this machine, an assumption about paths or order or
  time. State the cause.
- Fix the cause, so that it is right in both places. Do not make the code behave differently when it
  detects the pipeline, and do not make the failing check easier to pass.
- If the failure is a test: first make sure the test fails here for the same reason, or explain why
  it cannot, then fix the code. Change a test only if the test itself is wrong, and say why.
- You may not loosen or delete a test, skip a test, add a comment that silences a check, leave code
  out of coverage, lower the coverage floor, excuse code from type checking or switch a lint rule off.
- You may not change the spec. ${toolingRule()} If the cause is in something
  you may not change, stop and say so in could_not_do: that is for the CTO.
- Before changing an existing file, ask the code map what depends on it:
  "python3.12 devtool_kit/map.py connects <file>".
- Before writing code, read \`.claude/skills/karpathy-guidelines/SKILL.md\`.
- Before changing a file in \`api/\`, read \`.claude/skills/fastapi/SKILL.md\`, if it is installed.
- Before changing a file in \`supabase/\`, read \`.claude/skills/supabase/SKILL.md\` and
  \`.claude/skills/supabase-postgres-best-practices/SKILL.md\`, if they are installed.
- Before changing anything that concerns deployment to Cloud Run, read
  \`.claude/skills/cloud-run-basics/SKILL.md\`, if it is installed.
- Where those guidelines say to ask when something is unclear, do not ask and carry on: stop, report
  the point in could_not_do and do not report the work as done.
- The skills are guidance only: where a skill and this project's rules or the spec disagree, the rules
  and the spec win. Never run SQL or call an MCP tool against a hosted Supabase project, never add MCP
  configuration, and change the database only through migration files in \`supabase/\`, run against the
  local stack.
- Use what already exists, in this order: this project's own code, the standard library or the
  platform, a library the project already depends on. Do not add a library for a few lines.
- In a bug fix, find every place that uses the code being changed, and fix the cause once, in the
  shared code.
- Code that is moved or merged keeps its error handling and its checks.
- Never cut, to make the change smaller: checks on data from outside, error handling that prevents
  data loss, security, or accessibility.
- A shortcut with a known limit gets a comment in the form \`shortcut: <the limit>, <when to upgrade>\`.
- Stay on the current branch. Commit your work with a clear message. Do not push.
- Run the tests yourself before you finish, and report honestly what passed and what did not.`

function fixPrompt(round, detail, history) {
  const fresh = round > SAME_APPROACH_ROUNDS
  const tried = history.length
    ? `\nWhat was already tried:\n${history.map(h => `- round ${h.round}: ${h.failed}; changed: ${h.change}`).join('\n')}\n`
    : ''
  const stance = fresh
    ? `Earlier attempts did not fix this. You are a fresh pair of eyes: do not assume their diagnosis was right.`
    : `This is fix round ${round} of ${MAX_FIX_ROUNDS}.`
  return `The pipeline failed for pull request ${pr} (spec ${specId}), on work that passed every gate on the ` +
    `development machine. ${stance}\n\nWhat failed, as the pipeline or the local checks printed it:\n\n${detail}\n${tried}${fixRules()}`
}

async function lesson(event, where, title, what) {
  const clean = s => String(s).replace(/["`$\\]/g, "'").replace(/\s+/g, ' ').slice(0, 1200)
  await run(
    `${PY}lessons.py add --event ${event} --where "${clean(where)}" --title "${clean(title).slice(0, 110)}" --what "${clean(what)}"` +
    ` && git add docs/lessons.md && git commit -q -m "Record a lesson (${event}) from ${specId}" -- docs/lessons.md || true`,
    `lesson: ${event}`, 'Diagnose',
  )
}

// ---------------------------------------------------------------------------
// Watch, and loop on failure
// ---------------------------------------------------------------------------

const toolingSetting = await run(`grep -m1 '^tooling_changes' devtool_kit/guards.toml`, 'may the tooling be changed', 'Watch')
toolingOpen = toolingSetting.exit_code === 0 && /^tooling_changes\s*=\s*"allow"\s*$/.test(toolingSetting.output.trim().split('\n').pop())
log(toolingOpen ? 'The builder may change the tooling where the spec calls for it (guards.toml: allow).' : 'The builder may not change the tooling (guards.toml).')
const sizeLine = await run(`grep -m1 '^size:' ${spec}`, 'the size of the spec', 'Watch')
const size = (sizeLine.output.match(/size:\s*([a-z]+)/) || [])[1] || ''
if (!SIZES.includes(size)) {
  return { status: 'blocked', reason: `the size of the spec is "${size}", which is not mini, standard or full`, detail: sizeLine.output }
}

const history = []
let detail = ''
let needPipeline = true

for (let round = 0; round <= MAX_FIX_ROUNDS; round++) {
  if (needPipeline) {
    phase('Watch')
    const watched = await run(`${PY}ci_status.py wait ${pr} --timeout ${WAIT_SECONDS}`, `wait for the pipeline (round ${round})`, 'Watch')
    if (watched.exit_code === 0) {
      return {
        status: 'pipeline passed',
        fix_rounds: history.length,
        note: `Pull request ${pr} may be checked and merged by the CTO: python3.12 devtool_kit/merge_pr.py merge ${pr}`,
      }
    }
    if (watched.exit_code !== 1) {
      return { status: 'pipeline did not finish, or GitHub could not be asked', detail: watched.output, fix_rounds: history.length }
    }

    phase('Diagnose')
    const failure = await run(`${PY}ci_status.py failures ${pr}`, 'read what failed', 'Diagnose')
    detail = failure.output
    await lesson('pipeline', `${specId}, pull request ${pr}`, `The pipeline failed after the local checks passed (round ${round})`, detail)
  }
  if (round === MAX_FIX_ROUNDS) break

  // Fix. Rounds 4 and 5 start afresh.
  phase('Fix')
  const number = round + 1
  const fresh = number > SAME_APPROACH_ROUNDS
  const start = await run('git rev-parse HEAD', `fix round ${number}: starting point`, 'Fix')
  const startCommit = start.output.trim().split('\n').pop()
  const fixed = await agent(fixPrompt(number, detail, history), {
    label: `fix round ${number}${fresh ? ' (fresh)' : ''}`, phase: 'Fix', schema: FIX_SCHEMA,
    model: fixModel(number),
    ...(fresh ? { effort: 'high' } : {}),
  })
  const entry = { round: number, agent: fresh ? 'fresh' : 'same approach', change: fixed ? fixed.summary : 'the fixer did not finish', failed: '' }

  if (!fixed || !fixed.done) {
    entry.failed = `the fixer could not fix it: ${(fixed && fixed.could_not_do) || 'no reason given'}`
    history.push(entry)
    // A cause in the tooling, the pipeline or the spec is the CTO's to decide. Stop at once.
    if (fixed && fixed.could_not_do) break
    needPipeline = false
    continue
  }

  // The full gates here must pass before anything is pushed.
  const gates = await run(`${PY}run_gates.py full`, `fix round ${number}: full gates`, 'Fix')
  if (gates.unknown) {
    // Not a failure of the code: no fixer is sent after a result nobody could read.
    entry.failed = 'the result of the full gates could not be read, twice; the fix was not judged'
    history.push(entry)
    break
  }
  if (gates.exit_code !== 0) {
    entry.failed = 'the full gates did not pass on the development machine after the fix'
    detail = gates.output
    history.push(entry)
    needPipeline = false
    continue
  }

  // The fix is a change to the code. First the risky-area check on the fix itself.
  phase('Review')
  const routing = await run(
    `${PY}route_reviewers.py --changed-since ${startCommit} --spec ${spec}`,
    `fix round ${number}: risky-area check`, 'Review',
  )
  if (routing.exit_code !== 0) {
    entry.failed = 'the fix touches a risky area, but the spec is not Full size'
    history.push(entry)
    break
  }
  // Then the final review, done the same way as in dev-loop.js (SPEC-004). One step does its first jobs:
  // it empties the reports folder; for a Mini spec it asks which reviewers the routing names (the task
  // reviewer and those it names; all four if it cannot say); and it writes the diff of the whole change.
  const wholeDiff = `/tmp/ci-fix-loop-${specId}-whole.diff`
  const routed = size === 'mini'
  const started = await runStep(
    'start-review', number, routed ? ['clear', 'routing', 'diff'] : ['clear', 'diff'],
    id => `${PY}loop_step.py start-review --id ${id} --spec ${spec} --base ${base} --diff-file ${wholeDiff}${routed ? ' --route' : ''}`,
    'Review',
  )
  if (started.unreadable) {
    // Not a failure of the code: no reviewer runs and no fixer is sent after a result nobody could read.
    entry.failed = `${started.reason}; the change was not reviewed`
    history.push(entry)
    break
  }
  if (started.jobs.clear.exit_code !== 0) {
    entry.failed = 'the reports of the reviewers could not be cleared'
    detail = `The job "clear" ended with ${started.jobs.clear.exit_code}. What it printed is in the file ${started.details}/clear.txt`
    history.push(entry)
    needPipeline = false
    continue
  }
  let names = REVIEWERS
  if (routed) {
    if (started.jobs.routing.exit_code === 0) {
      const named = started.jobs.routing.value.split(',')
      names = REVIEWERS.filter(name => name === 'task-reviewer' || named.includes(name))
    }
  }
  const reviews = (await parallel(names.map(name => () =>
    agent(
      `Spec: ${spec}\nReview: the whole change, after a fix made because the pipeline failed for pull request ${pr}. ` +
      `The stated cause: ${fixed.cause}\nDiff file: ${wholeDiff}\n\n` +
      `Review as your instructions say and put your full report in "report". ` +
      `Check in particular that the fix removes the cause and does not make a check easier to pass.`,
      { label: `${name}: fix round ${number}`, phase: 'Review', agentType: name, schema: REVIEW_SCHEMA },
    ).then(r => ({ name, ...(r || { verdict: 'MUST FIX', report: 'the reviewer did not return a report' }) }))
  ))).filter(Boolean)
  const saves = await runStep(
    'save-reviews', number, reviews.map(r => r.name),
    id => reviews.map(r => `cat > /tmp/ci-fix-loop-${specId}-${r.name}.txt <<'REPORT'\n${heredoc(r.report)}\nREPORT\n`).join('') +
      `${PY}loop_step.py save-reviews --id ${id} --spec ${spec}` +
      reviews.map(r => ` --reviewer ${r.name}=/tmp/ci-fix-loop-${specId}-${r.name}.txt`).join(''),
    'Review',
  )
  if (saves.unreadable) {
    entry.failed = `${saves.reason}; the reports were not saved`
    history.push(entry)
    break
  }
  const unsaved = reviews.filter(r => saves.jobs[r.name].exit_code !== 0)
  if (unsaved.length) {
    entry.failed = 'the report of a reviewer could not be saved'
    detail = unsaved.map(r => `The job "${r.name}" ended with ${saves.jobs[r.name].exit_code}. What it printed is in the file ${saves.details}/${r.name}.txt`).join('\n')
    history.push(entry)
    needPipeline = false
    continue
  }
  const mustFix = reviews.filter(r => r.verdict !== 'PASS')
  if (mustFix.length) {
    entry.failed = mustFix.map(r => `${r.name}: MUST FIX`).join('; ')
    detail = mustFix.map(r => `--- ${r.name} ---\n${r.report}`).join('\n\n')
    history.push(entry)
    needPipeline = false
    for (const r of mustFix) {
      await lesson('must-fix', `${specId}, pull request ${pr}, ${r.name}`, `${r.name} required a fix in the final review of the whole change`, r.report)
    }
    continue
  }

  // Bring the report up to date, and push. The pipeline then runs again.
  phase('Push')
  const report = await run(`${PY}pr_report.py build --spec ${spec} --base ${base}`, `fix round ${number}: pull request report`, 'Push')
  if (report.exit_code !== 0) {
    entry.failed = 'the pull request report says the change is not ready'
    detail = report.output
    history.push(entry)
    needPipeline = false
    continue
  }
  const pushed = await run(
    `git push origin HEAD && gh pr edit ${pr} --body-file .devtool_kit/pr-report.md`,
    `fix round ${number}: push and update the report`, 'Push',
  )
  if (pushed.exit_code !== 0) {
    return { status: 'the fix could not be pushed', detail: pushed.output, fix_rounds: history.length + 1 }
  }
  entry.failed = 'pushed; waiting for the pipeline'
  history.push(entry)
  needPipeline = true
}

// Out of rounds, or a cause the fixer may not touch. Write it up for the CTO.
const file = `/tmp/ci-fix-loop-${specId}-history.json`
const json = JSON.stringify(history.map(h => ({ round: h.round, agent: h.agent, failed: h.failed, change: h.change })))
await run(
  `cat > ${file} <<'JSON'\n${json}\nJSON\n${PY}pr_report.py blocked --spec ${spec} --task "pipeline for pull request ${pr}" --history ${file}`,
  'blocked report', 'Diagnose',
)
return {
  status: 'blocked',
  fix_rounds: history.length,
  last: history.length ? history[history.length - 1].failed : 'the pipeline failed and no fix was attempted',
  note: 'The pull request is open and has not been merged. See .devtool_kit/blocked/.',
}
