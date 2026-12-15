---
name: wave-run
description: Use when executing one link of a prepared wave in a fresh session - a link start prompt exists and its predicates are unverified, a link's tasks are written but none has been dispatched, or a previous session died mid-link and its ledger must be picked up.
---

# Running one link of a wave

## Overview

One session runs one link. You are a **controller**: you dispatch, measure, record and
review.

**You do not edit files under the link's plan. Not product code, not test code, not a
spec, not an import, not a name, not a comment.** The only files you write are the ledger,
its `records.list`, the registry, the reports this skill names, the migration hold, and evidence
files through the evidence runner. There is no size below which this stops
applying, and no file type it excludes: a "one-line fix in a test" is a change that ships
without review, in a repo whose gates live in test files.

Core principle: **your context is the scarce resource, and the ledger is your memory.**
A session that reads task texts, pastes histories and reads transcripts dies halfway
through its own link and re-dispatches work it already did.

## When to use

- A link's start prompt exists and the link has not run.
- A link ran partway and the session was lost; the ledger says where it stopped.

Not for preparing a wave (`wave-prep`) and not for closing one (`wave-close`).

`references/reasons.md` holds the failures behind some rules here, by section. No step needs it:
read it only before you change a rule or when the owner asks why one exists. **A rule without
its reason next to it is still a rule.**

## The repo profile

This skill names no toolchain. The repo's suite commands, generated mirrors, reviewer
roster, evidence runner, the lines it adds to the reply contract and the traps of its stack
live in `.claude/wave-profile.md` (`wave-prep` writes it when it is missing). Wherever this
skill says **profile § X**, read that section; read nothing else of the profile into a
dispatch.

The **evidence runner** is profile § Evidence tooling: a command that records a command
line, its output and an `EXIT=` printed by the shell that ran it into one evidence file. A
repo without one writes the command into the file, then runs
`<cmd> >> <file> 2>&1; echo "EXIT=$?" >> <file>`.

**The link branch** is the start prompt's `**Branch:**`. When the WAVE's repo adaptations say that
links commit **on `main` in place**, the link branch is `main`, and nobody creates or switches a
branch. Two things differ there:

- The previous link is done when its registry row says `closed`, and its relay is committed. That
  replaces the `merge-base` check, which any commit on `main` passes.
- A commit that the ledger does not record is still a stop. Ask the owner whether the link may go on over it,
  and write `foreign <sha>` with the answer into the ledger; preflight accepts only those. Compare
  `git log --oneline <link base>..HEAD` with the ledger before each task base, before every review
  package (fix rounds and the whole-link review too) and before the final audit: a commit can land
  between two tasks. Tell the owner when a foreign commit touches a file that
  `"$WP/scripts/plan-extract" <plan>` lists (`WP` is `wave-prep`'s directory). Every reviewer and
  auditor whose range has a foreign commit gets its sha, with one line: it is not this link's work,
  and how the link's code works with it is still reviewed. No fix round edits its code without the
  owner's word.

## Preflight — every predicate, before the first dispatch

```bash
git status --porcelain                              # empty, or stop
git status --porcelain <generated mirrors>          # empty, or stop
git branch --show-current                           # the link branch, or stop
git log --oneline <link base>..HEAD                 # exactly the commits the ledger records, or stop
git merge-base --is-ancestor <prev-branch> main     # previous link is in main
```

`<generated mirrors>` is profile § Generated mirrors — tracked files a tool regenerates (an
OpenAPI client, a lockfile, a schema dump). Every `lint`, `test` and `type-check` can
silently rewrite one, so a dirty mirror turns an unrelated command into an unexplained diff.

`<link base>` is `git rev-parse HEAD` at the moment the link branch is created, or
at the link's start when that branch is `main` — the controller creates the ledger then and writes that sha as its first line. At a fresh
start the range is empty; when picking up a session that died mid-link it holds that
session's commits, and every one must appear in the ledger. Where sessions share a tree and
commit as the same git user, the ledger — not the author field — is what tells a foreign
commit from yours.

When the profile names a migration hold, compare its file with the ledger or the relay, by the
rules under "Before an irreversible step".

Then the link's own predicates from its start prompt. They come before the baseline, which
writes into `$R`.

Then the baseline, by the WAVE's **Baseline method** — its commands and the numbers it
says to record, into the ledger before the first dispatch. This skill does not carry its own
copy of those commands.

A baseline count may come from the previous link's close instead of a run: see "When a suite
need not run again".

**Any red predicate is a stop, not a note.** Foreign uncommitted work means another
session owns this tree. An unmergeable previous link means the wave is not ready. A red
suite means "was green → is green" has stopped being evidence. Name the cause, ask, wait.

## When a suite need not run again

A suite's **inputs** are its row in profile § Suites: the exact command, every tree-key path,
the environment command of profile § Evidence tooling, and the UTC date when the row says that
it reads the date. Each suite record is one file: the busy check, then the environment
command, then the suite. When the profile names check keys, `<evidence runner> --check <key>
<file>` writes all three and prints the record's `records.list` line.

**No green suite record counts, a fresh one included, until `evidence-check run` exits 0 on it**
with its row's exact paths. Check the records together, after the last suite, with one
environment record. `reds` only notes a change that was in the tree during a green suite; this
call decides whether it was on the suite's own paths. When it was, the suite runs again under a
new name, and the first record becomes `unclaimed` (after the evidence commit, only as step 5
below allows). If `reds` showed an overlap with it, first write that into the ledger. Everything that
overlapped is then proven again, alone: a suite is run again, a red is repeated and audited, and a
`base` red gets a plant at the head. Only then do the old lines become `unclaimed`.

| a record from | may stand for | when |
|---|---|---|
| this link | any later run of that suite in this link, the verification's included | `evidence-check run` exits 0 |
| the previous link: its latest listed record of that suite | this link's baseline only | `evidence-check run` exits 0 on that record, in the previous link's `$R`. Without the record or its raw log, the suite runs: `link-suites.txt` alone is not enough |
| a red run, or a suite whose row says `never` (a browser suite, a check against a live server) | nothing | — |

```bash
<evidence runner> "$R/<name>-env.txt" <environment command>
<evidence runner> "$R/check-<name>.txt" evidence-check run "$R/<record>.txt" --commit HEAD --command '<suite command>' \
  --path <path> --env "$R/<name>-env.txt"     # one --path per tree-key path, as the row writes it (`./` for the whole tree); --same-day when it reads the date
```

**Every call goes through the evidence runner**, several into one `check-<name>.txt` when they
are made together, each new batch into a new file, and the ledger names that file. A failed call
stays in it; its suite then needs a later call that passes, or a replacement. Nobody can repeat the call later: the
environment record is too old by then, and `HEAD` has moved. So the auditor checks the recorded
command against the row (every path, `--env`, `--same-day`) and its `EXIT=0`. `--env` is required
whenever the profile has an environment command. The check reads the tree key from before and
after the run, so a change during the run does not pass.

`evidence-check` exits 0 when the record stands for a run, and the ledger then names it. It
exits 1 when it does not: run the suite. **Exit 2 means that the check did not run. That is
neither a yes nor a no: find out why and run it again**, whatever the records looked like by
eye. Where the profile names the tool, only its exit 0 counts; a repo without it compares the
same things by hand, in the ledger.

Every full run of a profile § Suites row has a `suite` line in `records.list`, one inside a task
too, so that its overlaps are checked. Every suite the link needs still has one full, green run
**from this link** whose inputs equal those of the link's final code. A baseline that this link ran counts while its inputs still
equal those; one taken from the previous close never does.

## Series, the lock and other sessions

**Never message another session, list the sessions or read their logs.** Files, `git status`,
the busy check and the lock show what you need. Where a step needs an agreement, ask the owner,
and the owner tells whoever must know. A plan, profile or prompt that says to ask other
sessions is out of date: tell the owner in one line. Your own subagents are not other sessions.

When profile § Evidence tooling names a lock, these take it first: a full suite, a plant (in the
tree or in a copy), a series of either, and anything that **measures through** a running server
or the shared database, such as page frames or a probe. A `base` red or a control that runs tests takes the lock and the busy check too, and no
other control runs during a suite. Any other targeted test run, and a linter, need neither. The
order is **take the lock →
run the busy check before each suite and each plant → release the lock**, after the last run,
when a run fails, and when the busy check stops you. The lock covers a whole series; the busy
check does not, because something that does not use the lock can start between two plants.
A profile with a busy check and no lock keeps that check. Whoever runs the series does all of it.
A subagent shares your session, so your lock is its lock
too: never take it a second time.

- Taking it exits 1, or the busy check exits 1: something else has the host. Nothing runs. Wait,
  or ask the owner. One exception: `already held by this session` while none of your agents is
  running is a lock an agent left behind. Release it and start again: releasing your own
  session's lock is not breaking one.
- Either exits 2, or with anything but 0 and 1: nobody knows whether the host is free, so
  **nothing runs**, whatever the process list shows. Find out why. Never delete a lock file.
- The holder is `process: gone`: the session may have died, or been resumed under a new process.
  Give the owner the id, the reason and the time. **Only the owner's word for that id breaks a
  lock** (`break --id <id>`), however old it is.

The lock binds only sessions that look at it. It does not stop a write to a shared database, so
**a write pause, or a migration of a shared database, needs the owner's word each time**, just
before it starts.

## Permissions in the start prompt

The start prompt can give the owner's word in advance, in its Permissions table: one action, one
exact object, one condition per row. A row is good for one use. Just before acting, check the
object and the condition, and record both checks and the action. **Any difference cancels the
row**: another name, a second object, a condition that cannot be shown. Then stop and ask. A
deletion needs its own row; a row that allows making a thing does not allow deleting it. Every
other hard-to-undo action still needs the owner's word.

**A throwaway copy of the code in a container needs no word** when it is made from tracked files
only (`git archive`), holds no data from a shared database and never connects to one: every
command in it gets a test database address of its own, in the form profile § Evidence tooling
gives. A plain copy of the directory also takes ignored files, and a container's own settings
often point at the shared database. Tests that make their own databases **on the shared server**
connect to it too, and can drop them by force. A copy that does not meet all three needs the
owner's word. Removing a copy is a deletion and needs its row.

A refusal by a tool, a hook or the permission mode is final, permission row or not: do not try
another way, and report it.

## Before an irreversible step

An irreversible step changes something that a new commit cannot undo: it applies a migration to
a shared database, deletes or rewrites data there, or runs a destructive scenario. Each one
waits until all of this holds:

- Every review of the code at `HEAD` is settled, fix rounds included. At link verification these
  are the whole-link reviews, and the final suites stand for `HEAD` too ("When a suite need not
  run again"). The porcelain is empty.
- `evidence-check reds … --head HEAD` exits 0 over the whole list. Every stale red that its notes
  show ("The per-task loop", step 5) is proven again **and audited**.
- Every suite that profile § Suites requires for what the link has changed so far, and that the
  step waits for, has its line in the list. The check sees only records that exist.
- After any later commit, first have its diff reviewed and run every suite whose inputs it moved.
- The plan's own safeguards are done: its dumps, the rehearsal with its downgrade, and its
  checks. Just before the step, the object is checked to be exactly the one the plan names. A
  claim that the step rests on has a record, not only a sentence in a report.
- **Stop at the first result that differs** from the plan.

**Starting a service can be the irreversible step itself.** Some services apply every pending
migration when they start (profile § Run notes says which). From the moment a migration file is
in the tree until its step, nothing starts, restarts or recreates such a service, whatever the
reason, and no command applies it either. A suite that needs such a start (a browser suite that
has the stack stopped and then started again) cannot come before the step without applying the
migration: the owner decides the order, and the plan or the start prompt says it. When neither
says it, ask before you stop anything. When such a suite needs the stack stopped or started, you
do that yourself, never an implementer. Before the stop, record the two checks of profile § Run
notes in this order: the state of the migration files, then that no migration is pending.
**Immediately before every start, record the first check again: anything but the same clean
result is a stop, and you ask the owner.** Another session can add a migration while the service
is down. When a migration is pending, only the owner's order allows the start. The suite's busy
check runs before the stack is stopped. Implementers learn of such a service only from the reply
contract, so its line goes into every dispatch.

**A migration hold** (profile § Run notes, when the repo has one) is a second guard. The rule
above binds you with a hold too.

- **Make it before any dispatch, a fix round included, that may add or change a migration file.**
  The start prompt's `**Migration tasks:**` names those tasks. If this link's hold is not there, run
  the profile's check that a hold works, and make it with the profile's command. Its text is the
  link and the UTC time. When a migration file turns up that nobody planned, make the hold at once.
  Record the check, and write each making, with the hold's exact text, and each removal into the ledger.
- **The check fails:** the hold protects nothing yet. Make it anyway, tell the owner in one line, and
  go on under the rule above. Do not rebuild or restart anything for it.
- **A hold is this link's only when the file's text is exactly the last one in the ledger that was
  made and not removed.** Any other hold is someone else's: stop and ask the owner. Never remove
  it, and never apply a migration past it with a command that does not read it. If this link's
  hold is gone while its migration is pending, start nothing, make it again and tell the owner.
- **The owner's word for a migration step covers the removal of this link's hold**, just before
  the step. First record, with the profile's
  command that lists them, that the pending migrations are exactly the ones the owner named: the
  hold's end frees every pending migration, not only yours. If another one is pending, keep the hold and ask. Then compare the
  hold's text, remove the hold and apply. If the step stops before that, or the link still has a
  migration file that is not applied, make the hold again. Any other removal needs its own word.
- When a relay hands over a hold, its text goes into this link's new ledger, and the hold is then
  this link's.

**A migration that is frozen in the middle of a link** cannot wait for the whole-link review,
and nothing can be fixed in it later. Before it is applied, its own review and audit are closed,
its task's set is green at `HEAD`, and one more review has run, all on opus, over everything
**from the link base to `HEAD`**: every code reviewer whose layer the link touched so far, the
spec reviewer when the roster names one, and the schema reviewer when the roster has one. Give
each the plan's path too, with one more question: *does any later task of this plan need a
different schema?* Findings are fixed and reviewed again, and their reds are repeated **and
audited**, before the migration is applied. After that its file does not change: a later finding becomes a new
migration, and that is the owner's decision. The whole-link review still covers the whole link.

## The per-task loop

For each task, in order, one at a time:

1. `"$SDD/task-brief" <plan> <n>` → a path. `SDD` is the
   `superpowers:subagent-driven-development` scripts directory.
2. Write `git rev-parse HEAD` into the ledger as the task base, then dispatch the
   implementer **with the model named** from the link prompt's table.

   The dispatch prompt is exactly six parts, in this order: one line of context · the
   brief path · this task's gate rows, pasted exactly as `gate-rows` prints them (or its
   "no gate rows") · interfaces produced by earlier tasks · the report path · the reply contract.
   Anything else you are tempted to add is already in the brief.

   ```bash
   "$WP/scripts/gate-rows" <WAVE.md> --plan <link>=<plan> … --task <link>/T<n>   # WP is wave-prep's directory; one --plan per link
   ```

   The table in `WAVE.md` is the only source of a gate row, for implementers, reviewers and
   auditors alike. Any exit but 0 is a stop until the table is fixed, never "no gate rows":
   a row that names no task reaches nobody.

   The reply contract is fixed text, because no brief carries it: the lines below,
   verbatim, with profile § Reply contract inserted where marked, also verbatim, and every placeholder
   filled in: `<$R>` is the absolute path of the link prompt's `$R`.

   ```
   Run every command in the foreground; never end your turn while one is running.
   If `git branch --show-current` is not <link branch>, stop and report; never switch branches.
   Before every commit run the lint gates below on the files the task touched, and fix a non-zero exit before the commit, never commit one. After the commit, run them again through `<evidence runner> <file>`: that run, on the committed tree, is the evidence; a run made before the commit is not.
   <profile § Reply contract, verbatim>
   A planted red: commit the implementation first, so the diff shows only the plant. <when the profile names a plant tool> Plant only through it, one call per red: `<plant tool> tree --records <$R> --name <red> --expect '<the gate row's red text>' --replace <file> '<old text>' '<new text>' -- <the red's command>`, with `--busy '<busy check>'` when the profile names one and `--rebuild '<command>'` when the red runs on something built from the tree. It runs the steps below in their order, writes a cause record when the red's own record hides the matched line, and prints the `records.list` line: on exit 1 an `unclaimed` one, and exit 2 means it did not run or a restore failed, as its first line says. <without one> Copy the files to `<$R>/orig/<red>/`, never to a directory outside the repo, then mutate, `<evidence runner> <$R>/<red>-diff.txt git status --porcelain` and `<evidence runner> <$R>/<red>-diff.txt git diff -- <files>` first, then the run with `EVIDENCE_EXPECT='<the gate row's red text>'` into `<$R>/<red>-red.txt`, then read its cause and record what is missing, as below, then restore from the copy with plain `cp`, never `cp -p`, then `cmp` and `git diff --exit-code --stat -- <files>`, both through `<evidence runner> <$R>/<red>-restored.txt`.
   A plant in a copy of the code, when the brief or the dispatch asks for one, replaces the planting above. Commit first. All copies go into one directory, which the permission row below names when there is one. Make it first, once per task, in the container itself and never with `-p`: `<evidence runner> <$R>/t<n>-copies.txt <container exec> mkdir <directory>`. If that fails, stop and report it: the directory may be someone else's. A fix round of the task uses the same directory, and nothing uses its name again after it is deleted. After each commit, make one new clean copy of it, in a directory that does not exist yet: `<evidence runner> <$R>/t<n>-source-<k>.txt <the source command of profile § Evidence tooling, Code copy>`. For the first plant, `cp -R <clean> <planted>` to another new directory, and change only `<planted>`; a later plant may use the same `<planted>` once its restore has exited 0. `<evidence runner> <$R>/<red>-diff.txt <container exec> diff -ruN -x __pycache__ <clean> <planted>` must exit 1 and show only the plant, over the whole copy. The red's command names `<planted>` and runs with the same `EVIDENCE_EXPECT`, into `<$R>/<red>-red.txt`. Restore with plain `cp` from `<clean>`, and run the same `diff` command into `<$R>/<red>-restored.txt`: it must exit 0. Test output goes outside the copy; if a run still left a file there, that red is `unclaimed`, and a new `<planted>` replaces it. After the last plant made from `<clean>`, make a second clean copy of the same commit in the same way, and run `<evidence runner> <$R>/t<n>-clean-<k>.txt <container exec> diff -ruN -x __pycache__ <clean> <second>`: it must exit 0. If it does not, do not repair `<clean>`: that check and every red made from `<clean>` become `unclaimed`, and those reds are repeated from a newly made clean copy, never from `<second>`. <when the profile names a plant tool> The steps from `cp -R` to the restore's `diff` are one call: `<plant tool> copy --records <$R> --name <red> --expect '<the gate row's red text>' --clean <clean> --planted <planted> --exec '<container exec>' --replace <path in the copy> '<old text>' '<new text>' -- <the red's command, naming <planted>>`; it makes `<planted>` when it is missing and refuses one that differs from `<clean>`. The source copies and the clean check stay yours. Every copy that you make has its `source` line, and an abandoned plant gets an `unclaimed <red>` line, never `<red>-diff`. No shell ever stands between `<container exec>` and `diff`. Every command in a copy gets a test database address of its own, as here: <the command form of profile § Evidence tooling, Code copy>. <when the profile names a copy key> A run in a copy that is not a plant, such as the planned tests green in `<clean>` before the first plant, is `<evidence runner> --check <copy key> --copy <directory> <$R>/<name>.txt [<files>]`. The shared tree stays clean the whole time. Remove a copy only under one of these permission rows, word for word: <the rows of the start prompt for this task, or "none">. <when the profile names a plant tool> A plant the owner must allow mid-link is asked for by the line `<plant tool> row --at <the commit the copy is made of> --name <red> --expect '<red text>' --replace <path> '<old text>' '<new text>' -- <the red's command>` prints, pasted whole, with the same `--replace` the plant will run. A row copied from a review, a report or an audit is not asked: it names a line of another commit. A refusal of `row` is a plant that cannot be described yet: write its replacement first.
   A row whose proof is `red-before`: write its test first, at the task base, and before any other change run it through `<evidence runner> <$R>/<red>-red.txt` with `EVIDENCE_EXPECT='<the row's red text>'`; with check keys, `EVIDENCE_EXPECT='<the row's red text>' <evidence runner> --check <key> <$R>/<red>-red.txt <test files>`, the one check that runs on an uncommitted tree. The tree then holds the new test and nothing else, so the record's key is the task base and its porcelain names the test files alone; a code path there turns the record into a plant without its diff. Then write the code. It needs no plant, and its list line is `base <red> <task base> <text>`. Exit 99 from the runner means the red text missed or is not a regex: that record is `unclaimed`, and the next run gets a new name. When the code makes the red-before impossible (the test cannot compile against the old code, the module does not exist yet), say why in your report and prove the row with a plant at the head instead. Any other red on code not yet fixed is run the same way, before the fix.
   A row whose proof is `mutation`: after the commit, run the mutation command of profile § Mutation over the production files of `git diff --name-only <task base>..HEAD`, through `<evidence runner> <$R>/t<n>-mutation.txt`, and list it as `mutation t<n>-mutation <commit> <those files>`. Then `<evidence runner> <$R>/t<n>-mutation-lines.txt evidence-check mutation --report <profile § Mutation's report> --root <its root> --base <task base> --head <commit>`: every survivor it prints on a line you changed is killed by a test of this task, or named in your report with its reason and passed as `--accept <path>:<line>`, the path as the check printed it; it must read `EXIT=0`. A stub or a guard with two sites that no mutation operator expresses is still a hand plant, as its row says.
   <when profile § Cross-file index is not none> Answer "who reads, calls or imports this" from <the index paths of profile § Cross-file index> first, by the file's entries and their `in` and `out` edges; grep the tree only for what the index cannot show, and name in your report which you used.
   Read each red's cause in `<$R>/<red>-red.txt.raw.log`, or in the record itself when the runner keeps no full log. If a line of it is missing from the record, record it: `<evidence runner> <$R>/<red>-cause.txt grep -anF -e '<text of that line>' <$R>/<red>-red.txt.raw.log`, which must print the test's own line, not the command or the `EXPECT=` line. If the test runner itself shortened the difference, run the red again before the restore, or before the fix, with the runner's full-difference option, into `<$R>/<red>-cause.txt`.
   Before the first edit, at the task base, run through `<evidence runner> <file>` the base side of every comparison the task reports: the test count of each test module the task changes. After every plant, the restore proof above is part of the same deliverable. Your report lists each of these files; a task without them is not done.
   Your report ends with one line per red, control, clean copy, its check and full suite, for `records.list`: `<kind> <name> <commit> <text>`. The kind is `plant` (in the tree), `copy` (in a copy), `source` (how a clean copy was made) and `clean` (its check after the last plant), both with the clean copy's own directory as text, `suite` (a full run of a suite; its text is the exact command) or `suite-red` (one whose red is known and explained), `base` (a red on code not yet fixed), `control` (a check that must fail, such as a comparison that must find a difference, run with `EVIDENCE_EXPECT` so that a crash cannot pass for it; it must exit 1, or be listed as `control:<exit>`) or `unclaimed` (a red that proves nothing, a suite that the busy check stopped, or another suite record that does not count; its text is the reason and the name of what replaces it, and its commit is `-`). `<name>` is `<red>`, or for the other kinds the file name without `.txt`; `<commit>` is the one that the record's key names; `<text>` is the red text, or `-` for a `base` red whose row has none.
   Several test files in one command go in the suite's own order: sorted by path.
   <when the profile names check keys> Every test, lint, type-check and suite run that is not a plant is one call after the commit: `<evidence runner> --check <key> <$R>/<name>.txt [<files>]`, with the key and the file arguments that the profile or the brief names. It writes the busy check and the environment command into that file itself, runs the check exactly as its row in the profile's checks table writes it, and prints the line for `records.list`: copy that line into your report as printed. Exit 2 means it refused and wrote nothing: an unknown key, a flag beyond the row, an uncommitted change, a name already used, a name of another kind of record. Fix that cause and call it again under a new name. `--raw` belongs to the controller.
   <when the profile has an environment command and names no check keys> Each test, lint, type-check and suite record that is not a red holds one check, with the environment command just before it in the same file: `<evidence runner> <file> <environment command>`.
   <when the profile names a lock> Before a full suite, a plant (in the tree or in a copy), a `base` red or a control that runs tests, a series of these, or anything that measures through a running server or the shared database: `<lock> acquire --reason '<task and what runs>' --scope '<what it uses>'`. `<lock> release` after the last run, and also when a run fails or the busy check stops you. <when the controller holds it> The controller holds the lock: do not take or release it.
   <when the profile names a busy check> Before **each** suite, plant, `base` red and test-running control, the busy check is the first run in its record: `<evidence runner> <file> <busy check>`, or, with check keys, the one that `--check` writes into a suite's or a red's record. In a suite's record it comes before the environment command; for a plant it goes into `<red>-diff.txt`, before you change the file. No other control runs during a suite.
   <when profile § Run notes names a service that applies migrations when it starts; in every dispatch, whatever the task> Never start, restart or recreate <service>, not even through <the commands that do it>. If a step needs it, stop and report it: the controller does it.
   Never apply a migration to a shared database, by starting a service or by a command, not even in that migration's own step: stop before it and report, and the controller resumes you after the owner's word. Never make or remove a migration hold.
   Any exit but 0 from the lock or the busy check is a stop: report it. Never break or delete a lock, and never contact another session.
   Your commits carry code and tests only. Every evidence file goes into `<$R>`, which is gitignored, and you commit none of them; this overrides any step of the brief that saves evidence elsewhere or commits it. Every file name, `<red>` included, starts with `t<n>-`, your task number, unless the brief runs the link verification: its suite records are `link-<suite>.txt`, and no other record's name starts with `base-`, `link-` or `close-`, except an environment record that ends in `-env`. The evidence runner appends, so a run never writes to a file that another run or task made: a repeated run gets a new name.
   Every `EXIT=` you report or record is printed by the shell that ran the command (the evidence runner, or `; echo "EXIT=$?"` on the runner itself, never after a pipe); never type one, and a run without one is run again.
   Every line of an evidence file is written by the evidence runner; never prepend, append or edit one.
   Reply with exactly four lines: status · commits · tests (one line, Δ) · caveats.
   ```

   A full suite log is never committed: git gets its tree key (WAVE rule 5), the summary lines
   profile § Suites names and the runner's `EXIT=`. One full log reached 85 MB.

   **Implementers never switch branches.** The controller switches only where a step of these
   skills says so — the link branch at start, `main` at the `wave-close` merge — and never when
   the link branch is `main`.

   **You do not open the plan to write a dispatch.** A task that looks subtle is subtle in
   its own text, and the brief is that text — restating it in the prompt means the
   implementer reads it twice and you read it once too many. If you catch yourself
   reaching for the plan to warn the implementer about something, that warning belongs to
   the reviewer's attention list, not to the dispatch.
3. The implementer writes, tests, commits, writes its report **to a file**, and returns
   four lines: status, commits, one line about tests, caveats.

   Then check the branch against the reply, before the review:

   ```bash
   git branch --show-current                  # still the link branch
   git log --oneline <task base>..HEAD        # exactly the commits the reply names
   ```

   `<task base>` is the sha written into the ledger in step 2 — the same sha step 4 passes
   to `review-package` as `<base>`.

   When they match, write those shas into the ledger at once as this task's, before the review.
   After each fix round, check its own commits the same way, from the head before it, and write
   them too.

   A commit the reply does not name is foreign — another session committed on the shared
   tree mid-task. It is a stop, not a note: it rides into the review package and the merge
   unless someone decides otherwise. Ask the owner whether it stays on the branch.
4. `"$SDD/review-package" <plan> <base> <head>` → a path. Dispatch the reviewer **by the
   layer the task touched**, using the wave's reviewer roster (`WAVE.md` § Reviewers) —
   one code-reviewer per layer, and **both** for a vertical task: same diff file, two
   lenses. The prompt carries the brief path, the report path, the diff path and the
   task's gate rows, the foreign-commit lines when there are any, and the index line of the reply
   contract when profile § Cross-file index is not `none`. Nothing else: the persona
   lives in the agent, not in your prompt.

   **A plant round** is a task whose deliverable is reds and no code: its reviewer reads only the
   mutations the report marks as a deviation from the plan (a shape, a site or a case the plan did
   not name), with the diff and red records of those plants, and judges whether each is a
   realistic regression on the case's own axis. A plant round whose report marks no deviation
   gets no review. A fix round of a plant round that only replants gets no review either; a fix
   round with a commit keeps its review.

   Reviewer seats are read-only, so a dispatch never names a file for the reviewer to
   write. The verdict comes back as the reply; the controller saves it as
   `task-<n>-review.md` (or `final-review-<lens>.md`) next to the ledger. A reviewer
   handed a review path promises the file and writes nothing, and the ledger is left
   pointing at a file that does not exist.
5. Fix rounds if needed, then the gate audit; rounds 4-5 escalate one tier above whatever
   stalled.

   A green under a name filter is one reading, not determinism. A route witness passed a
   task, a close suite and a fix round, then failed 3 of 8 on clean `main`; the auditor
   accepted it only from a 20-run repeat whose evidence names the sha it ran on. Likewise,
   before the ledger records a plant's "prediction miss", re-run the same plant once on the
   same blob: two outcomes from one plant are timing, not the plan.

   **A task that claims a moved gate or a planted red is audited before it is complete.** Once
   the reviewer approves and every record of step 6 is there, copy the report's lines into
   `records.list`, beside the ledger, and run the mechanical half of the audit:

   ```bash
   evidence-check reds --records "$R" --list <ledger dir>/records.list --prefix t<n>- --head HEAD
   evidence-check reds --records "$R" --list <ledger dir>/records.list --head HEAD
   ```

   The first must exit 0. The second reads every earlier task's reds at this head: each problem
   it names for an earlier task's red, except a line the ledger records as accepted by the owner,
   is a red this task made stale. Repeat it before this task's audit, and run the second command
   again after every commit of a fix round, of this task or of the whole link.

   It checks that each red's records are all there and were written by the runner, with their
   exit, red text, key, order, plant and restore, that no red or suite run is missing from
   the list, and that no record a build copies whole holds private data: an email, a token, a
   home path, or this host's account name or uid. A record cannot be edited, so a private hit
   is a red made again without it, or the owner's decision. Its notes are for you and the auditor. They name the reds made before the head, and
   the files that changed since. **A red is stale when its gate, the code it tests or a helper
   either uses changed after it: repeat it before the audit.** A plant whose planted file
   or gate changed as code after its commit is a violation of `reds` itself: the gate is a file its
   command names, matched by its end. A `.py` file is compared without its comments and layout, any
   other file byte for byte. A change to docstrings alone is a note: repeat the red when its gate reads
   them, as a test of a published tool description or schema summary does. A helper and any other code it tests are left to you, by
   its notes. Once the new red is audited, the
   old line becomes `unclaimed <old> - replaced by <new>`. **After `docs(evidence): <link>`, a
   built file may only get more lines**: the new red's line goes at the end of the list and its
   records at the end of the file, and the committed builds keep the old red's records. `built
   --committed` accepts them there once the old line is `unclaimed`. A `base` red cannot be repeated, and
   its own fix and the first commit of its new test do not make it stale. If its gate or a helper
   changed after that commit, or the tested code changed after the fix, prove the gate at the
   head with a plant instead. On exit 1 the implementer fills what it names, and
   you run it again. A change that is not yours, under a plant, is a stop: ask the owner, and
   repeat the plant on a clean tree. Exit 2 means that nothing was checked. **It cannot say why a red went red, and it does not know the
   gate rows**: the auditor reads each cause and diff, and compares the list with the rows. A
   repo without the tool leaves all of it to the auditor.

   **A `red-before` red** is a `base` line keyed to the task base. `reds` reads its record at that
   commit, asks for no diff and no restore record, and writes two notes: the test files its tree
   held during the run, and the task's own commit as a change after it. Both are expected. The
   auditor reads the first against the row: the porcelain holds the gate's test files and nothing
   else. The staleness rule above still applies: its own fix and the first commit of its test are
   not stale, a later change to the gate, a helper or the tested code is.

   **A plant round** gets one check, not two reads of every plant: run
   `evidence-check sample --records "$R" --list <ledger dir>/records.list --prefix t<n>- --head
   HEAD --share 1/3 --floor 4` after `reds`, and dispatch the auditor once with **`plant round`**
   in the prompt and the sample's output. It reads the sampled reds in full, every `unclaimed`
   line, every plant the report marks as a deviation, and the list against the rows; the rest it
   takes from the `OK` of `reds`. A third of the round, at least four: the two measured rounds
   had 17 plants each, so the auditor reads 6 instead of 17, and the final audit draws its own
   sample at the link head, keyed to another commit, so a bad plant has two draws to be caught.
   A fix round that only replants gets this audit again and no review.

   Then dispatch the wave's evidence auditor with the ledger, `records.list` and the check's
   output, the task's report file, the task's gate rows and `$R` — not the diff.
   The task is not complete until the audit HOLDS. It is INCOMPLETE when a record is missing, a
   conclusion is wrong, or **a claim that a decision, a gate or an irreversible step rests on**
   is not shown: the implementer fills that, and the task is audited again. A report that only
   claims more than is shown, with nothing resting on it, comes back as HOLDS with a **Report
   limits** section. Copy each limit word for word into the ledger and into the link's final
   report, and go on. **The auditor decides what is a limit, never you.** Save the verdict, with
   the model that gave it, as `task-<n>-audit.md` next to the ledger, and each later audit of the
   task as `task-<n>-audit-<k>.md` (`k` from 2): **every verdict is in its file before the next
   step**, and none overwrites another. A task that claims no gate gets no audit.

6. **You check that every required record exists; you do not repeat the ones that count.**
   List them yourself, never from the report: profile § Suites' per-task set, applied to
   `git diff --name-only <task base>..<head>`, with the exact commands. Check each record with
   `evidence-check run` at the task's head ("When a suite need not run again"), `--env` included,
   with `--path ./` for a check whose row names no paths. One that exits 0 counts, whoever made it.
   **Run only what is missing or does not count**, into `$R`. A wrong commit, a dirty tree,
   another command or environment, or an exit other than 0 does not count, however small the
   difference looks.

   **The set is the per-task set, not the full suites.** Full suites run once per link, at its
   verification task, one at a time; per task the profile names which change (a model, a shared
   module, a generated mirror) also earns one full suite. A profile with no per-task set: the
   task's own test files, the gates its rows name, the lint gates and the type-check. A
   multi-file test run goes in the suite's own order. The per-task audit reads a task's Δ from
   the collection count of the files it touched; the suite totals are proven by the link's one
   full run.

   Once the audit holds (or the review approves, for a task with no gate), write the ledger and
   print the status line. The task's records stay in `$R`, and nothing is committed for them
   (WAVE rule 5).

**Two implementers never run at once.** They conflict in a shared tree.

## Context economy — the rules that cost no quality

**The files a controller opens during a link, in full:** the link's start prompt · the
ledger · the registry · `records.list` · report files written by implementers · the paths that `task-brief` and
`review-package` return · the output of commands you ran, `gate-rows` included.

The plan file is not on that list. `task-brief` reads it for the implementer and
`review-package` frames it for the reviewer; both take its path as an argument, which is
not the same as you reading it. A controller that opens the plan has started paying, in
the one budget the link cannot refill, for information two subagents already have.

| rule | why |
|---|---|
| Never paste task text into a prompt; pass the brief path | otherwise the whole plan settles into your context and is re-read every step |
| Never paste the history of previous tasks | a real session reached a 42k-character prompt that was 99% pasted history |
| The diff reaches the reviewer as a **file**, never through your context | |
| Reports are files; you receive four lines | |
| Your own suite runs go in the background, through the evidence runner, each into a new record in `$R`; read the summary lines and `EXIT=` | full suite output is thousands of lines. This is the controller's rule; implementers run in the foreground (the reply contract) |
| The `EXIT=` you read is one the runner's shell wrote into the record; a record without one is re-run, never summarised | a typed or missing exit code is the one number nobody re-checks, and `\| tail` reports the tail's |
| Your own targeted runs follow profile § Run notes | the controller's plant runs are evidence too, and go green about nothing the same way |
| Never read a subagent transcript | they are larger than everything else combined |
| The ledger is your memory | after a compaction, trust the ledger and `git log`, not recollection |

## Status after every task

Print this — the owner should never have to ask what is left:

```
✅ Task 2/4 · link B2 (5 of 6) · sonnet · 2 fix rounds
   suite 1796 → 1800 (Δ +4: tasks +3 vs +3, close +1 of allowance +2, failed 0)
   remaining: 2 tasks in link · 5 tasks in wave · 1 link after this
```

Δ, never absolutes. "Suite green" is not a status. The `tasks` and `close` figures are the
link's running totals against the link's forecast, so a 20% divergence is judged at the
link's last task, not at task 1. Tests the task's plan text asks for count
against the **tasks** forecast; tests a review fix or evidence round adds count against the
**close allowance** (WAVE link prompt, Forecast).

## The end of a link: reviews, then suites, then irreversible steps, then evidence

All reviews and audits here are on opus. Keep this order:

1. **Review the whole link, once the last task that changes files is complete** and before its
   verification task starts.
   - **The page, by eye**, when the link changes a screen: the controller takes the lock and
     shoots light and dark frames at desktop and mobile width against the running app and compares them with
     the signed-off mockup, before the two reviews below. A value glued to its unit and
     stripped of its muted style («11,4г» for «11,4 г») passed the task review, both final
     lenses' first pass and the whole suite; only the frames showed it.
   - **The code**: the whole link's diff against its base, with the link's gate rows
     (`gate-rows … --link <link>`) — every code-reviewer whose layer
     the link touched, all over the **whole** range. Each has so far seen only its own tasks;
     the seams between tasks are what this pass exists for.
   - **The diff against the spec**, only when `WAVE.md` § Reviewers names a spec reviewer
     (a `spec-reviewer` agent is the reference implementation) **and** its `**Spec:**` line
     is a path. It gets the same whole-link diff file, the spec path from `WAVE.md`, and the
     link's plan path — the reviewer reads the plan, you do not. Save its verdict as
     `final-review-spec.md` and report it beside the other lenses, never merged into them or
     ranked against them: a link can pass the code and still build the wrong thing.

   Fix what they find now. That includes small things in a file that a suite reads, a comment or
   a test text too: fixed at the close, it moves the suite's key, and the suite runs again. The
   reviewer who found a thing reviews its fix; every other reviewer whose layer the fix touches
   reviews it as well. A fix that touches a gate, the code it tests, a helper it uses or one of
   its reds repeats those reds and is audited.
2. **The verification task: its final suites.** Any record of this link that still stands for a
   run is used ("When a suite need not run again"); the rest run once, and are then checked in
   the same way.
3. **Its irreversible steps**, under "Before an irreversible step", and the audit of the task
   when it claims a gate or a red.
4. **The evidence against the logs**, as below.

**A later commit of code, tests or documents, the verification task's own included, goes back
through steps 1 and 2**: its diff is
reviewed, and each suite whose inputs it moved runs again. Only `docs(evidence)` commits are
exempt. A record of the harness-style suite whose key is the whole tree is made last.

**The evidence audit** goes to the wave's evidence auditor (`WAVE.md` § Reviewers; a
`gate-evidence-auditor` agent is the reference implementation, and a repo without one must
supply the role before trusting this stage). Did each gate this link claims to have moved
actually go red, and for our reason? A gate that was already red, or red because of a
neighbouring session, proves nothing about this link. It never moves the tree: a gate it cannot
prove read-only comes back UNPROVEN with the command, and running that command is yours.

1. `evidence-check reds … --head <link head>` over the whole list, with no `--prefix`, must exit
   0. Compare the list with the suites that profile § Suites requires for this link's changes.
2. For each task whose audit HOLDS, `evidence-check sample --records "$R" --list <ledger
   dir>/records.list --prefix t<n>- --head <link head>` names the reds that are read again.
   Neither you nor the implementer chooses them.
3. Dispatch the auditor with **`final audit`** in the prompt, and the ledger, `records.list`,
   the check's output and the samples, the report files, every `task-<n>-audit*.md` with the
   model that gave it, this link's gate rows (`gate-rows … --link <link>`), the link's commit
   range and `$R` — **not** the review-package diff. Its agent file says what it reads in full and what it samples. A repo
   without the tool has the auditor read everything.
4. Save its verdict, with the model that gave it, as `final-audit.md` next to the ledger before
   anything else, and every re-audit, after a fix or a dispute, as `final-audit-<k>.md` (`k`
   from 2). Copy its Report limits word for word into the ledger and the link's final report.
   A verdict that is only in a reply is lost with the session, and its limits with it.

**The files for git.** Once the evidence audit holds on the final records and nothing is left to
fix, build them as WAVE rule 5 says. Take the record names from `evidence-check files`, and then:

```bash
evidence-check built --records "$R" --list <ledger dir>/records.list --reds "$E/reds.txt" \
  --suites "$E/link-suites.txt" --suites-pattern '<the WAVE pattern>'   # --excerpt <record> for an excerpt the WAVE allows
```

It makes every copy again and compares it byte for byte, compares the records with the list, and
looks for private data. On exit 1, fix the cause and build again. A private-data hit is always
the owner's decision. **On exit 2 nothing was compared, and nothing is committed.** After exit 0
the files need no audit round of their own, because the final auditor has already read the
records for names and other private data that no pattern finds. A third file, and a repo
without the tool, still go to the auditor, who compares each file with its records. Then commit
them as one `docs(evidence): <link>` and write its sha into the ledger.

Review is a stage of the link, not an option. A wave that skipped it found four defects
in a later review that its green suite never saw.

## Gates: the ways they stay silent

Watch for these while reviewing — each has shipped in a real codebase:

- **Path-scoped rules.** Files leave the perimeter; the gate walks a smaller tree and
  stays green.
- **Pinned equalities.** A count that must be lowered in the same commit, or the lint stays
  red for the rest of the link. Read the new value from the failure; never guess it.
- **Discriminating pairs.** Half of a `not.toContain(<file>)` becomes true *by absence*
  when the file is deleted.
- **Environment-green.** A gate that passes because of how it was run, not because of what
  the code does.

One more, below the gates: **a mock agrees with its own fixture.** A unit test that asserts
`push({ name: X })` on a mocked router passes for any `X`, including a layout parent that
renders an empty view. Navigation to a route name a task introduces or copies from the plan
needs one case on the real router that lands where the user should — a plan's route name
shipped a blank page past four green reviews this way.

These five are the controller's attention list. The full catalogue — twelve classes, plus
how a number rots and how an exit code hides behind `| tail` — lives in the evidence
auditor agent, and is not to be copied back here.

## When the link cannot finish

Release the lock if this session holds it. Keep this link's migration hold, and name it in the
ledger. Commit no evidence: the records stay in `$R`, and the
next session continues with them. Record
in the ledger where it stopped, what is committed, where `$R` is, and what the next session
needs.
`wave-close` reads the ledger, so a link can be closed from a fresh session; the close
prompt it starts from is written by this session, as `wave-close` describes under "When
closing moves to a fresh session".

## Red flags

**Violating the letter of these rules is violating their spirit.** Each line below was
said by a controller that had already read this skill.

- "It's a one-line fix, faster if I just do it."
- "This file isn't really code."
- "Let me just look at the plan quickly to check what Task N means."
- "The suite is green, so the link is done" — green is not a delta.
- "This gate was already red, probably unrelated" — read its cause before believing that.
- "The check could not run, but the records looked fine" — exit 2 is not a pass.
- "It's a tiny fix after the review" — it gets its review and its suites before anything
  irreversible.
- "The lock's owner is dead, so it's free" — only the owner of the repo breaks a lock.
- "The table clearly means this object" — another name is another object.
- "I'll write the ledger at the end of the link" — the ledger is written per task, because
  the session may not reach the end.
