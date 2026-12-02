export const meta = {
  name: 'dev-loop',
  description: 'Build one approved spec, with effort matched to its size: per task build and gates (and review, for a Full spec), up to five fix rounds; then full gates, the final review and a pull request',
  whenToUse: 'After the CTO has approved a spec. Arguments: { spec: "docs/specs/SPEC-001-name.md", base: "main", tasks: [optional] }',
  phases: [
    { title: 'Prepare', detail: 'the spec is approved and intact; the branch is not main' },
    { title: 'Plan', detail: 'split the spec into tasks (a Mini spec is one task)' },
    { title: 'Build', detail: 'per task: test first, code, fast gates' },
    { title: 'Review', detail: 'per task: the risky-area check; for a Full spec, the routed reviewers' },
    { title: 'Finish', detail: 'full gates, the final review, independent review, report' },
    { title: 'Pull request', detail: 'push the branch, open the pull request, then watch the pipeline' },
  ],
}

// ---------------------------------------------------------------------------
// The fixed parts. An agent cannot change any of these.
// ---------------------------------------------------------------------------

const MAX_FIX_ROUNDS = 5          // after the first attempt
const SAME_APPROACH_ROUNDS = 3    // rounds 1-3 continue the approach; 4-5 start afresh
const REVIEWERS = ['task-reviewer', 'security-reviewer', 'payments-reviewer', 'test-reviewer']
const PY = 'python3.12 devtool_kit/'
// A report is written to a file through a shell heredoc that ends at a line reading REPORT.
// A report holding that line would end it early and the rest would run as commands.
const heredoc = text => String(text).split('\n').map(l => (l.trim() === 'REPORT' ? `> ${l}` : l)).join('\n')

// A model for each role (SPEC-004). Reviewer agents name their own model in .claude/agents/.
const MODELS = { plan: 'opus', build: 'sonnet', fix: 'sonnet', fixFromRoundFour: 'opus', routine: 'haiku' }
const fixModel = round => (round > SAME_APPROACH_ROUNDS ? MODELS.fixFromRoundFour : MODELS.fix)

// Effort by spec size (SPEC-004). The gates do not depend on the size.
const EFFORT = {
  mini: { plan: false, reviewAfterTask: false, finalReviewers: 'routed' },
  standard: { plan: true, reviewAfterTask: false, finalReviewers: 'all' },
  full: { plan: true, reviewAfterTask: true, finalReviewers: 'all' },
}

const spec = args && args.spec
const base = (args && args.base) || 'main'
if (!spec) {
  return { status: 'refused', reason: 'no spec was given: pass { spec: "docs/specs/SPEC-...md" }' }
}
const specId = (spec.match(/SPEC-\d{3}/) || ['SPEC-000'])[0]

const RUN_SCHEMA = {
  type: 'object',
  properties: {
    exit_code: { type: 'integer', description: 'the number on the last line of the output; the script reads that line itself' },
    output: { type: 'string', description: 'the last 150 lines the command printed, unedited' },
  },
  required: ['exit_code', 'output'],
}

const BUILD_SCHEMA = {
  type: 'object',
  properties: {
    done: { type: 'boolean', description: 'true only if the work is committed and you ran the tests' },
    summary: { type: 'string', description: 'what you changed, in two or three sentences' },
    could_not_do: { type: 'string', description: 'anything you could not do or are unsure of; empty if none' },
  },
  required: ['done', 'summary', 'could_not_do'],
}

const REVIEW_SCHEMA = {
  type: 'object',
  properties: {
    verdict: { type: 'string', enum: ['PASS', 'MUST FIX'] },
    report: { type: 'string', description: 'your full report, in the layout your instructions give' },
  },
  required: ['verdict', 'report'],
}

const PLAN_SCHEMA = {
  type: 'object',
  properties: {
    tasks: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          id: { type: 'string', description: 'short id such as T1' },
          title: { type: 'string' },
          description: { type: 'string', description: 'what to build, and which files it likely touches' },
          criteria: { type: 'array', items: { type: 'string' }, description: 'the acceptance criteria this task proves, e.g. AC-1' },
          depends_on: { type: 'array', items: { type: 'string' }, description: 'ids of tasks that must be finished first' },
        },
        required: ['id', 'title', 'description', 'criteria', 'depends_on'],
      },
    },
  },
  required: ['tasks'],
}

const EXIT_MARK = 'LOOP_EXIT_CODE'
const LOOP = 'dev-loop'
const UNKNOWN_CODE = 1       // the exit code given when a result could not be read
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

// The reason a builder or fixer gave for stopping without finishing; empty if it finished or gave none.
const stoppedWith = result => (result && !result.done && result.could_not_do) || ''

const buildRules = () => `
Rules for this work:
- Build what the spec at ${spec} says, and nothing it does not say.
- Test first. For each acceptance criterion in this task: write the test, tag it with a comment
  "proves: ${specId} AC-N", run it, and confirm it fails because the behaviour is missing (not because
  of a typo or an import error). Save that failing output to docs/specs/evidence/${specId}/<task id>.txt.
  Only then write the code that makes it pass.
- Three kinds of code need a test tagged for them, or the gap check fails:
  every API route needs a test of who may call it, tagged "access: <METHOD> <path as declared>";
  every database table needs a test of its access rule that calls the database directly, tagged
  "access-rule: <table>"; every file handling money needs a test that sends the same
  request twice, tagged "duplicate-request: <file path>".
- Each part's tests must write their results as JUnit XML into .devtool_kit/test-results/ by running the
  part's own test command; do not write into .devtool_kit/ yourself.
- The quality checks apply to all the code. Never leave code out of coverage, lower the coverage
  floor, excuse code from type checking or switch a lint rule off, in pyproject.toml or anywhere else.
  If coverage is short, write the missing test.
- You may only fix the code and its tests. You may not loosen or delete a test, skip a test, add a
  comment that silences a check, or change the spec. If the spec is wrong or impossible, stop and say
  so in could_not_do.
- ${toolingRule()}
- Before changing an existing file, ask the code map what depends on it:
  "python3.12 devtool_kit/map.py connects <file> [<file> ...]". Read the files and tests it names, and
  keep them working.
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

function buildPrompt(task, round, history) {
  const head = `You are building one task of an approved spec.\n\nSpec: ${spec}\n` +
    `Task ${task.id}: ${task.title}\n${task.description}\n` +
    `Acceptance criteria covered by this task: ${task.criteria.join(', ') || 'see the spec'}\n`
  if (round === 0) {
    return `${head}\nRead the spec in full first.\n${buildRules()}`
  }
  const last = history[history.length - 1]
  if (round <= SAME_APPROACH_ROUNDS) {
    return `${head}\nThe work is already on this branch. It did not pass: this is fix round ${round} of ${MAX_FIX_ROUNDS}.\n\n` +
      `What failed:\n${last.failed}\n\nDetails:\n${last.detail}\n\n` +
      `Earlier rounds, for context:\n${history.map(h => `- round ${h.round}: ${h.failed}; changed: ${h.change}`).join('\n')}\n\n` +
      `Fix the cause of each failure. Do not work around a check.\n${buildRules()}`
  }
  return `${head}\nA previous attempt at this task did not pass after ${round - 1} fix rounds. ` +
    `You are a fresh pair of eyes: this is fix round ${round} of ${MAX_FIX_ROUNDS}.\n\n` +
    `Do not assume the earlier approach was right. Read the spec, read the code on this branch, and ` +
    `decide whether to repair it or to redo the part that keeps failing.\n\n` +
    `What still fails:\n${last.failed}\n\nDetails:\n${last.detail}\n\n` +
    `What was already tried:\n${history.map(h => `- round ${h.round}: ${h.failed}; changed: ${h.change}`).join('\n')}\n${buildRules()}`
}

async function reviewAll(reviewers, what, diffFile, phaseName) {
  const results = await parallel(reviewers.map(name => () =>
    agent(
      `Spec: ${spec}\nReview: ${what}\nDiff file: ${diffFile}\n\n` +
      `Review as your instructions say and put your full report in "report".`,
      { label: `${name}: ${what}`, phase: phaseName, agentType: name, schema: REVIEW_SCHEMA },
    ).then(r => ({ name, ...(r || { verdict: 'MUST FIX', report: 'the reviewer did not return a report' }) }))
  ))
  return results.filter(Boolean)
}

// Record a lesson in the inbox. The same lesson is not added twice.
async function lesson(event, where, title, what) {
  const clean = s => String(s).replace(/["`$\\]/g, "'").replace(/\s+/g, ' ').slice(0, 1200)
  await run(
    `${PY}lessons.py add --event ${event} --where "${clean(where)}" --title "${clean(title).slice(0, 110)}" --what "${clean(what)}"` +
    // Commit it at once: an uncommitted file makes the pull request report refuse the gate results.
    ` && git add docs/lessons.md && git commit -q -m "Record a lesson (${event}) from ${specId}" -- docs/lessons.md || true`,
    `lesson: ${event}`, 'Review',
  )
}

async function writeBlocked(task, history) {
  const file = `/tmp/dev-loop-${specId}-${task.id}-history.json`
  const json = JSON.stringify(history.map(h => ({ round: h.round, agent: h.agent, failed: h.failed, change: h.change })))
  await run(
    `cat > ${file} <<'JSON'\n${json}\nJSON\n${PY}pr_report.py blocked --spec ${spec} --task "${task.id}: ${task.title.replace(/"/g, "'")}" --history ${file}`,
    `blocked report: ${task.id}`, 'Review',
  )
}

// ---------------------------------------------------------------------------
// Prepare: nothing starts without an approved, untampered spec
// ---------------------------------------------------------------------------

phase('Prepare')
// The four jobs of this step run together, by one script, in one command.
const prepared = await runStep(
  'prepare', 0, ['spec', 'branch', 'tooling', 'size'],
  id => `${PY}loop_step.py prepare --id ${id} --spec ${spec}`, 'Prepare',
)
if (prepared.unreadable) {
  return { status: 'blocked', reason: `${prepared.reason}; nothing was built` }
}
const preparedJob = name => prepared.jobs[name]
if (preparedJob('spec').exit_code !== 0) {
  return {
    status: 'refused',
    reason: 'the spec is not approved, or it was changed after approval',
    detail: `what the check printed is in ${prepared.details}/spec.txt`,
  }
}
const branchName = preparedJob('branch').value
if (preparedJob('branch').exit_code !== 0 || branchName === 'main' || branchName === 'master') {
  return { status: 'refused', reason: 'work is never done on main: create the feature branch first' }
}
toolingOpen = preparedJob('tooling').exit_code === 0 && preparedJob('tooling').value === 'allow'
log(toolingOpen ? 'The builder may change the tooling where the spec calls for it (guards.toml: allow).' : 'The builder may not change the tooling (guards.toml).')
const size = preparedJob('size').value
const effort = Object.hasOwn(EFFORT, size) ? EFFORT[size] : null
if (!effort) {
  return { status: 'blocked', reason: `the size of the spec is "${size}", which is not mini, standard or full`, detail: `see ${prepared.details}/size.txt` }
}

// ---------------------------------------------------------------------------
// Plan
// ---------------------------------------------------------------------------

phase('Plan')
let tasks
if (!effort.plan) {
  // A Mini spec is one task. Nothing is split, and a list passed in is not used.
  tasks = [{
    id: 'T1',
    title: 'the whole spec',
    description: 'Build everything the spec says, covering every acceptance criterion.',
    criteria: ['every acceptance criterion in the spec'],
    depends_on: [],
  }]
} else {
  tasks = args.tasks
}
if (effort.plan && (!tasks || !tasks.length)) {
  const plan = await agent(
    `Read the approved spec at ${spec} and split it into tasks for a builder. Each task is small enough ` +
    `to build and review on its own, covers one or more acceptance criteria, and together the tasks cover ` +
    `every criterion exactly once. Order them so that each can be built after the ones it depends on. ` +
    `Do not add anything the spec does not ask for.`,
    { label: 'split the spec into tasks', phase: 'Plan', schema: PLAN_SCHEMA, model: MODELS.plan },
  )
  tasks = (plan && plan.tasks) || []
}
if (!tasks.length) {
  return { status: 'refused', reason: 'the spec could not be split into tasks' }
}
log(`${tasks.length} task(s): ${tasks.map(t => t.id).join(', ')}`)

// ---------------------------------------------------------------------------
// Build and review, one task at a time, in order
// ---------------------------------------------------------------------------

const finished = []
const blocked = []

for (const task of tasks) {
  const waitingOn = (task.depends_on || []).filter(id => blocked.includes(id))
  if (waitingOn.length) {
    blocked.push(task.id)
    log(`${task.id} not started: it depends on blocked task(s) ${waitingOn.join(', ')}`)
    continue
  }

  const start = await run('git rev-parse HEAD', `${task.id}: starting point`, 'Build')
  const startCommit = start.output.trim().split('\n').pop()
  const diffFile = `/tmp/dev-loop-${specId}-${task.id}.diff`
  const history = []
  let passed = false

  for (let round = 0; round <= MAX_FIX_ROUNDS && !passed; round++) {
    const fresh = round > SAME_APPROACH_ROUNDS
    const built = await agent(buildPrompt(task, round, history), {
      label: round === 0 ? `${task.id}: build` : `${task.id}: fix round ${round}${fresh ? ' (fresh)' : ''}`,
      phase: 'Build',
      schema: BUILD_SCHEMA,
      model: round === 0 ? MODELS.build : fixModel(round),
      ...(fresh ? { effort: 'high' } : {}),
    })
    const change = built ? built.summary : 'the builder did not finish'
    const entry = { round, agent: fresh ? 'fresh' : 'same approach', change, failed: '', detail: '' }

    if (!built || !built.done) {
      const stopped = stoppedWith(built)
      entry.failed = stopped ? `the builder stopped and did not finish: ${stopped}` : 'the builder could not complete the task'
      entry.detail = (built && built.could_not_do) || ''
      history.push(entry)
      // A builder that gave a reason has met something only the CTO can settle: no round may guess.
      if (stopped) break
      continue
    }

    // Gate: the fast set. Only exit code 0 counts.
    const gates = await run(`${PY}run_gates.py fast --changed-since ${startCommit}`, `${task.id}: fast gates`, 'Build')
    if (gates.unknown) {
      // Not a failure of the code: no fixer is sent after a result nobody could read.
      entry.failed = 'the result of the fast gates could not be read, twice; the code was not judged'
      history.push(entry)
      break
    }
    if (gates.exit_code !== 0) {
      entry.failed = 'the fast gates did not pass'
      entry.detail = gates.output
      history.push(entry)
      continue
    }

    // Which reviewers, decided by script from the files touched.
    const routing = await run(
      `git diff ${startCommit}..HEAD > ${diffFile}; ${PY}route_reviewers.py --changed-since ${startCommit} --spec ${spec}`,
      `${task.id}: which reviewers`, 'Review',
    )
    if (routing.exit_code !== 0) {
      // The change touches a risky area under a spec that is not Full. No fix
      // round can repair that: the spec has to change, which is the CTO's call.
      entry.failed = 'the change touches a risky area, but the spec is not Full size'
      entry.detail = routing.output
      history.push(entry)
      break
    }
    // Reviewers after each task: for a Full spec only. Smaller specs are reviewed once, at the end.
    if (effort.reviewAfterTask) {
      const reviewers = REVIEWERS.filter(name => routing.output.split('\n').map(l => l.trim()).includes(name))
      if (!reviewers.includes('task-reviewer')) reviewers.unshift('task-reviewer')

      const reviews = await reviewAll(reviewers, `task ${task.id}: ${task.title}`, diffFile, 'Review')
      const mustFix = reviews.filter(r => r.verdict !== 'PASS')
      if (mustFix.length) {
        entry.failed = mustFix.map(r => `${r.name}: MUST FIX`).join('; ')
        entry.detail = mustFix.map(r => `--- ${r.name} ---\n${r.report}`).join('\n\n')
        history.push(entry)
        for (const r of mustFix) {
          await lesson('must-fix', `${specId}, task ${task.id}, ${r.name}`, `${r.name} required a fix in ${task.id}: ${task.title}`, r.report)
        }
        continue
      }
    }
    passed = true
  }

  if (passed) {
    finished.push(task.id)
    log(`${task.id} passed`)
  } else {
    blocked.push(task.id)
    await writeBlocked(task, history)
    await lesson('blocked', `${specId}, task ${task.id}`, `${task.id} did not pass in ${history.length} attempts: ${task.title}`, history[history.length - 1].failed)
    log(`${task.id} BLOCKED after ${history.length} attempt(s): ${history[history.length - 1].failed}`)
  }
}

if (blocked.length) {
  return {
    status: 'blocked',
    finished,
    blocked,
    note: 'Nothing was pushed. The work is on the branch. See .devtool_kit/blocked/ for each blocked report.',
  }
}

// ---------------------------------------------------------------------------
// Finish: the whole change, full gates, all four reviewers, the second model
// ---------------------------------------------------------------------------

phase('Finish')
const wholeDiff = `/tmp/dev-loop-${specId}-whole.diff`
const wholeTask = { id: 'whole', title: 'the whole change', description: 'Fix what the full gates or the reviewers found in the whole change.', criteria: [] }
const wholeHistory = []
let ready = false

for (let round = 0; round <= MAX_FIX_ROUNDS && !ready; round++) {
  if (round > 0) {
    const fresh = round > SAME_APPROACH_ROUNDS
    const fixed = await agent(buildPrompt(wholeTask, round, wholeHistory), {
      label: `whole change: fix round ${round}${fresh ? ' (fresh)' : ''}`, phase: 'Finish', schema: BUILD_SCHEMA,
      model: fixModel(round),
      ...(fresh ? { effort: 'high' } : {}),
    })
    wholeHistory[wholeHistory.length - 1].change = fixed ? fixed.summary : 'the builder did not finish'
    const stopped = stoppedWith(fixed)
    if (stopped) {
      // The fixer stopped with a reason: no further round, and the blocked report carries it.
      wholeHistory.push({
        round, agent: fresh ? 'fresh' : 'same approach', change: fixed.summary,
        failed: `the fixer stopped and did not finish: ${stopped}`, detail: stopped,
      })
      break
    }
  }
  const entry = { round, agent: round > SAME_APPROACH_ROUNDS ? 'fresh' : 'same approach', change: '', failed: '', detail: '' }

  // Fresh: before a pull request nothing is reused, so every part is checked again (SPEC-003).
  const gates = await run(`${PY}run_gates.py full --fresh`, 'full gates, nothing reused', 'Finish')
  if (gates.unknown) {
    // Not a failure of the code: no fixer is sent after a result nobody could read.
    entry.failed = 'the result of the full gates could not be read, twice; the code was not judged'
    wholeHistory.push(entry)
    break
  }
  if (gates.exit_code !== 0) {
    entry.failed = 'the full gates did not pass'
    entry.detail = gates.output
    wholeHistory.push(entry)
    continue
  }

  // The final review, done the same way as in ci-fix-loop.js (SPEC-004). One step does its first jobs:
  // it empties the reports folder, so that no earlier report can count; for a Mini spec it asks which
  // reviewers the routing names (the task reviewer and those it names; all four if it cannot say);
  // and it writes the diff of the whole change.
  const routed = effort.finalReviewers === 'routed'
  const started = await runStep(
    'start-review', round, routed ? ['clear', 'routing', 'diff'] : ['clear', 'diff'],
    id => `${PY}loop_step.py start-review --id ${id} --spec ${spec} --base ${base} --diff-file ${wholeDiff}${routed ? ' --route' : ''}`,
    'Finish',
  )
  if (started.unreadable) {
    // Not a failure of the code: no reviewer runs and no fixer is sent after a result nobody could read.
    entry.failed = `${started.reason}; the change was not reviewed`
    wholeHistory.push(entry)
    break
  }
  if (started.jobs.clear.exit_code !== 0) {
    entry.failed = 'the reports of the reviewers could not be cleared'
    entry.detail = `The job "clear" ended with ${started.jobs.clear.exit_code}. What it printed is in the file ${started.details}/clear.txt`
    wholeHistory.push(entry)
    continue
  }
  let finalReviewers = REVIEWERS
  if (routed) {
    if (started.jobs.routing.exit_code === 0) {
      const named = started.jobs.routing.value.split(',')
      finalReviewers = REVIEWERS.filter(name => name === 'task-reviewer' || named.includes(name))
    }
  }
  const reviews = await reviewAll(finalReviewers, 'whole change', wholeDiff, 'Finish')
  // Save each report through the script, so the pull request report reads
  // the reviewers' own words and not a summary. A review that left no record does not count.
  const saves = await runStep(
    'save-reviews', round, reviews.map(r => r.name),
    id => reviews.map(r => `cat > /tmp/dev-loop-${specId}-${r.name}.txt <<'REPORT'\n${heredoc(r.report)}\nREPORT\n`).join('') +
      `${PY}loop_step.py save-reviews --id ${id} --spec ${spec}` +
      reviews.map(r => ` --reviewer ${r.name}=/tmp/dev-loop-${specId}-${r.name}.txt`).join(''),
    'Finish',
  )
  if (saves.unreadable) {
    entry.failed = `${saves.reason}; the reports were not saved`
    wholeHistory.push(entry)
    break
  }
  const unsaved = reviews.filter(r => saves.jobs[r.name].exit_code !== 0)
  if (unsaved.length) {
    entry.failed = 'the report of a reviewer could not be saved'
    entry.detail = unsaved.map(r => `The job "${r.name}" ended with ${saves.jobs[r.name].exit_code}. What it printed is in the file ${saves.details}/${r.name}.txt`).join('\n')
    wholeHistory.push(entry)
    continue
  }
  const mustFix = reviews.filter(r => r.verdict !== 'PASS')
  if (mustFix.length) {
    entry.failed = mustFix.map(r => `${r.name}: MUST FIX`).join('; ')
    entry.detail = mustFix.map(r => `--- ${r.name} ---\n${r.report}`).join('\n\n')
    wholeHistory.push(entry)
    for (const r of mustFix) {
      await lesson('must-fix', `${specId}, whole change, ${r.name}`, `${r.name} required a fix in the final review of the whole change`, r.report)
    }
    continue
  }
  ready = true
}

if (!ready) {
  await writeBlocked(wholeTask, wholeHistory)
  return { status: 'blocked', finished, blocked: ['whole change'], note: 'Nothing was pushed. See .devtool_kit/blocked/.' }
}

// The second model, and then the pull request report, which reads what the independent review wrote.
// One step, run once: running the independent review again would cost money.
const finishing = await runStep(
  'finish', 0, ['independent', 'report'],
  id => `${PY}loop_step.py finish --id ${id} --spec ${spec} --base ${base}`, 'Finish', { once: true },
)
// What the independent review did: exit code 0 is done, 3 is not done, anything else is a failure.
function independentSays(finish) {
  if (finish.unreadable) return 'could not be read'
  const code = finish.jobs.independent.exit_code
  if (code === 0) return 'done'
  if (code === 3) return 'not done'
  return `failed (${code})`
}
const independentReview = independentSays(finishing)
if (finishing.unreadable) {
  return { status: 'not ready', finished, independent_review: independentReview, note: `${finishing.reason}. Nothing was pushed.` }
}
if (finishing.jobs.report.exit_code !== 0) {
  return {
    status: 'not ready',
    finished,
    independent_review: independentReview,
    note: 'The report says the change is not ready. Nothing was pushed.',
    report: `what the report printed is in ${finishing.details}/report.txt`,
  }
}

// ---------------------------------------------------------------------------
// Pull request. The loop opens it; only the CTO merges it.
// ---------------------------------------------------------------------------

phase('Pull request')
const pr = await run(
  `git push -u origin ${branchName} && gh pr create --base ${base} --title "${specId}: $(grep -m1 '^title:' ${spec} | cut -d: -f2- | xargs)" --body-file .devtool_kit/pr-report.md`,
  'push the branch and open the pull request', 'Pull request', { once: true },
)

if (pr.exit_code !== 0) {
  return {
    status: 'ready, but the pull request could not be opened',
    finished,
    independent_review: independentReview,
    pull_request: pr.output,
  }
}

// The pipeline now runs on GitHub. Watch it, and if it fails, fix and push
// until it passes or five fix rounds are used. The loop still never merges.
const opened = (pr.output.match(/\/pull\/(\d+)/) || [])[1]
let watched = { status: 'not watched: the pull request number could not be read' }
if (opened) {
  try {
    watched = await workflow('ci-fix-loop', { pr: Number(opened), spec, base })
  } catch (error) {
    watched = { status: `not watched: ${error && error.message ? error.message : error}` }
  }
}

return {
  status: 'pull request open',
  finished,
  independent_review: independentReview,
  pull_request: pr.output,
  pipeline: watched,
}
