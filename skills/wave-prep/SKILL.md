---
name: wave-prep
description: Use when a feature's sub-plans are written and the wave has not started - plan files exist but no wave documents do, the order of links is unrecorded, per-task models are unassigned, or plans may have gone stale against the current tree.
---

# Preparing a wave

## Overview

A wave is N written sub-plans of one feature, executed one link per session. This skill
produces the documents a wave runs on, **without reading a plan body**.

Core principle: **count what can be counted, judge only what needs judgment.** Six plans
of one real wave are 3752 lines. A controller that reads them spends ~120k tokens before
the first dispatch, and a prompt built from that reading has contradicted the plan body
in both directions.

## When to use

- Sub-plans exist; `<wave>-WAVE.md` does not.
- A wave's plans were written before a neighbouring wave landed, and nobody has checked
  whether their addresses still resolve.
- A wave was prepared, then re-ordered or re-scoped.

Not for writing plans. This skill executes nothing and plans nothing.

`references/reasons.md` holds the failures behind some rules here, by section. Read it only
before you change a rule or when the owner asks why one exists. **A rule without its reason
next to it is still a rule.**

## Quick reference

| step | who does it | cost |
|---|---|---|
| 1 discover plans, derive order | you | grep |
| 2 count structure | `scripts/plan-extract` | zero tokens |
| 3 probe plans and profile against the tree | `scripts/plan-probe`, `scripts/profile-probe` | zero tokens |
| 3b refresh the cross-file index | profile § Cross-file index | zero tokens |
| 4 judge complexity and gates | one subagent per plan | ~60 lines each |
| 5 write wave documents | you | — |
| 6 review gate | reviewer subagents, only if needed | — |
| 7 print the wave-start block | you | — |

Scripts live in this skill's directory. Address them through it — a bare
`scripts/plan-extract` resolves to the repo's own `scripts/` and fails:

```bash
WP="$(dirname "$0")"   # or the skill's base directory as given to you
"$WP/scripts/plan-extract" docs/superpowers/plans/<wave>-<link>.md
"$WP/scripts/plan-probe"   docs/superpowers/plans/<wave>-{a0,a1,a2}.md --quiet
```

`docs/superpowers/plans/` is where `superpowers:writing-plans` writes plans; every
path in this skill assumes it. A repo that keeps plans elsewhere substitutes its own
directory throughout — nothing else changes.

## The repo profile

The three wave skills name no toolchain. What they would otherwise guess — suite commands
and their tree keys, generated mirrors, the reviewer roster, the evidence runner, the gate
roster, the lines the reply contract adds, the traps of the stack — lives in one tracked
file, `.claude/wave-profile.md`, and the skills cite it as **profile § X**. Its template is
`references/profile.md`; the section names there are the ones the skills cite, and
`references/profile-example.md` shows one filled in.

No profile yet: ask the owner for each value once, with your guess from the tree as the
recommendation, and write the profile before the wave documents. A profile is the repo's,
not the wave's — waves read it, and only a lesson about the repo's stack goes back into it.

## Step 1 — discover and order

`<wave>` is the plans' shared stem, `<link>` each plan's suffix. Both are derived from
filenames, never invented.

**The glob catches this skill's own output.** `<wave>-WAVE.md`, `<wave>-LINK-*-PROMPT.md`,
`<wave>-HANDOFF-*.md` and any older `<wave>-EXEC-PROMPT.md` share the stem — the chassis
wave's glob returns eleven files for six plans. Exclude those four suffixes before doing
anything else, and re-preparing a wave is what makes this matter, not a first run.

Order comes from what each plan states as its precondition, not from alphabetical order.
If two plans do not order each other, that is a real ambiguity: ask the owner, once, with
your recommendation.

## Step 2 — count the structure

`plan-extract` prints task count, task titles, every declared file, the forecast table
and the global constraints. Everything in it is counted from the file.

**Task headings are matched at any level.** Real plans state tasks as both `## Task N`
and `### Task N`; a `### Task`-only grep reports zero of nine and says nothing. If the
script exits with "no Task N heading", the plan is malformed — do not proceed with zero.

## Step 3 — probe the plans against the tree

```bash
"$WP/scripts/plan-probe" <plans in execution order> --quiet
```

Paths a plan creates count as existing for every plan after it, so a forward reference
between links is not reported as missing.

**Probe against the tree the plan will run on.** Probing an already-executed plan against
a later tree reports every move it performed as a defect. At wave start that tree is the
wave base; later, `wave-close` re-probes only the next plan.

Read the grades — they mean different things:

| grade | meaning | usual action |
|---|---|---|
| `MOVED` | the path is gone and that filename lives elsewhere | the plan points at an address a neighbouring link moved — fix or re-pipeline |
| `DEAD` | path gone, its directory gone too | same, and the plan's mental model of the tree is older than you thought |
| `MISSING` | a `Modify:`/`Delete:` target is absent | usually real; sometimes an earlier task moves it in prose instead of declaring `Create:` |
| `COLLISION` | a `Create:` target already exists | the link may have partly run already |
| `TAIL` | a section stands below the last task | the last task's brief is cut to the end of the file and takes it: link-level sections (verification, review record) go above Task 1 |
| `NEGATED` | a step proves absence with `! grep` / `! git grep` | `!` also passes a bad pattern, path or revision: rewrite with `absence-check`, or end the command with `; test $? -eq 1` |
| `NEW?` | absent, but its directory is live | normally a file the plan creates — informational |

Exit 1 means *something needs a look*, not *the plan is broken*.

Then the profile, against the same tree:

```bash
"$WP/scripts/profile-probe" --quiet       # .claude/wave-profile.md by default
```

It re-finds every address the profile names — paths, `HEAD:<path>` tree keys, agents, make
targets, npm scripts. A stale profile is worse than a stale plan: every dispatch of every link
copies it. A red line is fixed in the profile before the wave documents are written, because
WAVE.md copies from it.

## Step 3b — refresh the cross-file index

When profile § Cross-file index is not `none`, run its freshness check for the paths the plans
declare (`plan-extract` lists them). When the index is older than the last commit that touched
one of them, run the profile's refresh command before step 4, so that every digest reads the
tree as it is. The index answers "who reads, calls or imports this" in one lookup; a grep over
the tree answers it one file at a time and misses the dynamic call.

## Step 4 — one judgment subagent per plan

Dispatch one subagent per plan. It reads the plan in full; you never do. Give it the
plan path, the extract and, when profile § Cross-file index is not `none`, the index paths for
its AFFECTED lines, and require **at most 60 lines** back in this shape:

```
TASKS: <n>
MODEL PER TASK: T1 <tier> — <one line why>   (one row per task)
GATES: <link>/T<n> — <gate file or name> — <form> — <proof> — <red text> — <how it can stay silent>   (one row per gate the plan touches)
AFFECTED: <file the plan changes> ← <who reads, calls or imports it, from the cross-file index; "no index" when the profile has none>
EXTERNAL FIXTURES: <task> — <format> — real artifact in hand: yes | no
PREDICATES: <predicate>   (start conditions, as predicates, not descriptions)
COLLISIONS: <task or plan> ↔ <task or plan> — <shared file or interface>
STALE SUSPICIONS: <what looks older than the tree>
SPEC: <the design spec path the plan cites, or none>
THIRD EVIDENCE FILE: <its name — its records — the reason the plan gives, or none>
```

**The proof column says how the row's red is made**, and `gate-rows` refuses a row without one:

| proof | when | the red |
|---|---|---|
| `red-before` | the task adds the test and adds or changes the behaviour it pins | the new test runs against the unchanged code, at the task base, before the code is written |
| `plant` | the test pins behaviour that already exists; the task is a refactor; or the code makes a red-before impossible (the row says why) | a mutation of the finished code, after the task's commit |
| `mutation` | the gate is a unit case on a file the task changes, and profile § Mutation names a tool | the tool's run over the task's changed files; every survivor on a changed line is killed or named |

`red-before` is the default: a plant proves the same red for about three agents more (the
implementer's round, a review and an audit), and the test's own first run proves it for none.
A browser-suite row gets `plant` only in one of three risk classes, named after a colon:
`plant: keyboard` (keyboard and accessibility halves), `plant: navigation` (navigation and
history), `plant: waits` (a wait or locator that could accept any final state). Every other
browser-suite row is `red-before`. A browser-suite gate with no red-before possible and no risk
class is a finding for the owner at this step, never a plant at run time.

For every `red-before` row the subagent also checks the task's order: the step that writes the
test comes before the step that writes the code, in the same task. A test that lands after its
code, or in a later task, is a finding (fix in place: move the step). A `red-before` row whose
gate file a later task of the same link also changes is a finding too: that task stales the red,
and the link re-proves it by a plant anyway. Make the row a `plant`, run once on the link's last
commit; `gate-rows` refuses the `red-before` form.

**GATES is checked against the roster, not against memory.** Give each subagent the gate
roster as it is on disk — the listing commands of profile § Gate roster, run now, their
output handed over whole (every file, not only the ones whose names look like tests).

The subagent writes the roster to `.superpowers/sdd/<wave>/gates-<link>.md`, outside its
60 lines: one row per file it judges to be a gate (a guard, a contract, a ratchet, a
boundary or an `*_is_armed` file) — `moved` or `not moved`, with the declared plan file
that moves it or the reason it cannot. A listed file it leaves out is named with a reason. Its GATES section then lists only the `moved` rows, in the WAVE table's
own shape (`task | gate | form | proof | red text | how it stays silent`), and every one of them goes
into the WAVE's "Gates this wave moves" table, **the only source of a gate row**. The same
subagent then replaces the rows in its plan with one line, `Gate rows: <wave>-WAVE.md § Gates
this wave moves`, and changes nothing else there; compare its diff with the table. Then check the
table against every plan:

```bash
"$WP/scripts/gate-rows" docs/superpowers/plans/<wave>-WAVE.md --plan <link>=<plan> …   # one --plan per link
```

It must exit 0: a row with no task, or with a task its plan lacks, reaches no implementer. A
gate missing from that table is a gate no implementer runs
and no reviewer reads: a wire-agreement gate was left out of one wave's table and stayed red
for two commits.

**EXTERNAL FIXTURES:** a task that writes a fixture of an external format (a provider
dump, an export file, a third-party payload) runs after the real artifact is in hand. A hand-written fixture encodes what its author expected the
format to be: one wave's fixtures were green while the real file stopped the import twice, on
kinds of rows that no fixture had. **Every `no` is
an owner question** — obtain the artifact, or accept the fixture knowingly — asked before the
link starts and written into that link prompt's "Open owner decisions" with the answer.

Model tiers, from a wave that measured them:

| tier | the work looks like |
|---|---|
| `haiku` | greps and a run; no decisions |
| `sonnet` | mechanical multi-file work, or a component whose code the plan already contains |
| `opus` | many judgment calls, new test design, a ratchet whose value must be read from a failure, an i18n conversion with per-string decisions |

Reviewers: floor `sonnet`; a task at `opus` gets an `opus` review; the final link review is
always `opus`. In a fix loop, rounds 4-5 escalate one tier above whatever stalled.

**Always name the model.** An omitted model inherits the controller's — the most
expensive one — and voids the table.

## Step 5 — write the wave documents

See `references/templates.md` for all four.

| document | holds |
|---|---|
| `.claude/wave-profile.md` | only when missing — the repo's values, see "The repo profile" |
| `docs/superpowers/plans/<wave>-WAVE.md` | the spec path, order and why, gates lens, model policy, baseline method, the don't-do list |
| `docs/superpowers/plans/<wave>-LINK-<id>-PROMPT.md` | start predicates, per-task models, forecast Δ, relay pointer |
| `.superpowers/sdd/<wave>/wave.md` | the registry: link status, measured numbers, deferred minors, issues, decisions |

**Permissions.** List the actions of each link that need the owner's word (a dump, a copy of
data, a deletion, a drop, an irreversible step) and ask for them in one question. Each yes goes
into that link prompt's Permissions table as its own row, with the exact object and the
condition; a deletion is always its own row, and a write pause or a migration of a shared
database is never in the table, because it needs the owner's word when it starts. An action
without a row is asked for when its time comes.

**Nothing is stated in two documents.** The model table lived in one wave prompt and was
then copied verbatim into every relay; one fact with two sources drifts.

The registry lives under `.superpowers/` **because that path is gitignored**. Wave state
must survive the `git switch` between link branches; a tracked registry travels with the
branch and lies the moment a link merges.

All of these documents are written in English.

**Old local records.** `du -sh .superpowers/sdd/*/evidence-*/` lists the record directories of
earlier links (the WAVE template's rule 5) with their sizes. For each one whose wave has an
`## Outcome`, ask the owner whether to delete it. Delete it only on a yes: its full logs exist
nowhere else.

## Step 6 — review gate

Dispatch plan reviewers when a plan carries no recorded review, or when the probe found
`MOVED`/`DEAD`/`MISSING`: an architecture-level reviewer plus the reviewer for each layer
the plan touches. These are **plan** reviewers (do the plans hold up?), distinct from the
**code** reviewers `wave-run` dispatches per task. Record both rosters in `WAVE.md`
§ Reviewers so no link has to re-derive them.

Whatever the gate, check every route name a frontend plan tells a task to navigate to
against the router's own definition: a name that resolves to a layout parent, not a leaf,
renders a blank page that no mocked-router test can see.

And check every command a plan quotes as evidence, because each of these read green in one
wave while running nothing:

- **A grep run inside a container uses only flags its grep has.** A BusyBox grep rejects
  `--include`, and one plan's forecast "0 / EXIT=1" was exactly what the crash printed.
  Rewrite it for the host, or as `find … | xargs grep`.
- **An absence check never takes its verdict from the end of a pipe.** `grep … | wc -l`
  prints 0 for "nothing found" and for "grep failed" alike. The check is a tool whose exit is
  the verdict and which runs its own base control (profile § Evidence tooling).
- **A gate's named witness reaches its subject.** Open the test and find the call that runs the
  subject: the revision it migrates to, the route it drives, the symbol it imports. One wave named
  the test of migration 071 as the downgrade witness of 074; it never runs 074. A witness that
  cannot reach its subject is replaced, or the row says the gate has none.
- **A gate's red is its own assertion failing, not the test failing to reach it.** Each row
  names its red text: the line the run fails on. A red the test's own assertion produces counts,
  before the task or under a mutation — a refusal that does not happen (`DID NOT RAISE`, a row
  admitted), a wrong value, a constraint's name in the expected refusal. A red raised before the
  assertion is reached does not: a migration revision not found, a relation or module that does
  not exist yet, a constructor rejecting a field. It proves only that the test runs, and the row
  names a mutation of the finished code instead. Read the red text against the client too: a
  test client that re-raises server exceptions never shows the 500 a row expects. In one wave
  four rows were written the second way, each went red for a reason it was not about, and each
  cost an audit round.
- **A gate's red text is copied from a measured red, never typed.** Run the red — at the base,
  or under the row's mutation — and copy the line the runner printed. A line written from the
  test's source drops what the runner adds: one row named an assertion without the runner's
  `assert ` prefix and was rewritten at close. pytest 9 prints `DID NOT RAISE` with the bare class
  name, where older versions printed `<class '…'>`: match the bare name, or a pattern that takes
  both forms, such as `DID NOT RAISE .*\bConflict\b`. The red text is a Python regex: a copied
  line escapes `[ ] ( ) { } . * + ? |`, or the brief hands it over as written for a run with
  `EVIDENCE_EXPECT_FIXED=1` (the plant tool's `--fixed`), whose record names it escaped. pytest
  prints a failed bare assert as `E  assert …` or `E  AssertionError: assert …`; the runner
  matches either, so the row names the line as it was measured.
- **A file-count forecast counts the files the plan creates.** A gate that reports how many
  files it checked (a type checker's "N source files", a linter's file total) moves with every
  `Create:` inside its scope, support modules and test helpers included. One wave missed that
  forecast by one in two links, each time on a new helper module.
- **Every forecast row names two records, its before and its after.** A row that cannot name
  both is removed. In one link an auditor could not prove a row, because its before figure
  stood only in the plan.
- **A `plant` row for a browser-suite gate names its risk class**, and a `red-before` row's task
  writes its test before its code. A plant round is the costliest proof there is: one measured
  round of 20 vitest plants ran 7 minutes and then cost three agents per replanted case; each
  browser-suite plant cost about two minutes of rebuilds. The proof column is where that cost is
  decided, and it is decided here, not by the implementer.
- **A `mutation` row exists only when profile § Mutation names a command**, and only for a unit
  gate on a file the task changes. The tool proves the changed lines; a test stub or a guard with
  two sites is still a hand plant, because no mutation operator expresses it.
- **A changed rule is searched for by its subject, not by its old words.** For each rule a plan
  changes (a limit, a default, a step, a cost), search the decision records and rule documents
  for its subject, and read each one that mentions it. The findings list them, or say `none`:
  `<rule> → <document> — the plan changes it | the plan must change it | it still holds`. One
  review found no copy of a changed rule, while a decision record still stated it in other words.
- **The last task is the link verification, and its order is suites, then irreversible steps.**
  `wave-run` reviews the whole link before that task, so no task after it changes code, tests or
  documents. A migration that is applied to a shared database in the middle of a link is
  named in the plan, with the review `wave-run` runs before it ("Before an irreversible step").
  **One exception to the order:** when a link has a migration, and a suite or probe of its
  verification must start a service that applies migrations on start (profile § Run notes), that
  start would be the migration. Ask the owner for the order, and write it into the plan and the
  link prompt.
- **No step contacts or checks other sessions.** Documents of earlier waves may still say to ask
  them, tell them or wait for them. Never copy that: an agreement is with the owner, and a lock,
  where the profile has one, replaces a notice.
- **Profile § Prep checks**, each one, against every plan.
- **A close task's diff range starts at the link base, not the wave base.** A range from the
  wave base reads every earlier link's commits as this link's.

Findings become **one** question to the owner: fix in place · re-pipeline separately ·
accept knowingly. A plan whose addresses moved is normally a re-pipeline, not an edit in
flight — silently patching a stale plan hides how stale it was.

## Step 7 — hand the wave to its first session

Print the first link's prompt as a paste-into-a-fresh-session block. That block is the
whole of "start the wave"; there is no separate starter document.

## Common mistakes

| mistake | what happens |
|---|---|
| Reading plan bodies to build the prompt | ~120k tokens spent before the first dispatch, and the wave dies mid-way |
| Trusting a plan's own count of its tasks | prose and body disagree; only the grep is evidence |
| Probing every plan against today's tree | executed links report their own moves as defects |
| Copying the model table into each link prompt | two sources for one fact |
| A gate row left in a plan as well as in the WAVE | two red texts for one gate, and one of them is wrong |
| A gate row without a proof, or a browser plant without its class | the implementer decides the proof at run time, and picks the plant |
| Filing issues for what the review found | no issue is created without the owner's answer |

## Red flags

- "I'll just skim the plan to see how hard the tasks are" — that is what the digest
  subagent is for.
- "The probe printed a lot, it's probably noise" — read the grades; `MOVED` is never noise.
- "The plan says three tasks" — count them.
- "I'll pick models later" — later is the dispatch, and the dispatch inherits opus.
