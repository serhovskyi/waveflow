# Wave document templates

All three are written in English. Fill every angle bracket; a template shipped with a
placeholder still in it is an unfinished document.

---

## `docs/superpowers/plans/<wave>-WAVE.md`

Everything every link shares. Never repeat any of it in a link prompt.

```markdown
# Wave: <name>

One session per link. Memory between links is the ledger and `git log`, never the dialogue.

**Spec:** `<the design spec the plans implement — the digests' SPEC: line; if they disagree or all say none, ask the owner once; "none" if there is none>`

## Role

The session running a link is a **controller**, not an implementer. It writes no product
code: a controller's own fix skips review and pollutes the context that has to last the
whole link. Use `superpowers:subagent-driven-development` for the per-task machinery.

## Repo adaptations that override the canonical skill

State the ones that are true here, and only those. Each line is a rule a link would
otherwise learn the hard way. Common ones, as examples of the shape:

- **Worktree or branch in place.** If the stack cannot come up in a worktree (an
  `external: true` volume, containerized commands), work on a branch instead:
  `git switch -c <branch prefix>-<link>` from a fresh `main`.
- **A link starts only after the previous link is in `main`.** Each plan states this as its
  own precondition. If a start predicate fails, the usual cause is an unmerged previous
  link, not a defect in the plan — ask rather than starting from an old `main`.
- **Whether the tree is shared.** Where it is, foreign uncommitted work at preflight is a
  stop.
- **Generated mirrors.** Name every tracked file a tool rewrites (API client, lockfile,
  schema dump); `wave-run` checks them at preflight.
- **Commit trailer:** `Co-Authored-By: Claude <model> <noreply@anthropic.com>`, naming the
  model that wrote the commit. A plan or brief never writes a model's name into it: the
  harness gives each subagent a reminder naming its own model, and that reminder outranks a
  brief — two links of one wave carried Sonnet trailers under a brief that said Opus.

<then profile § Adaptations, verbatim>

## Reviewers

The rosters, named once for the whole wave, copied from profile § Reviewers. `wave-prep`
step 6 uses the plan reviewers; `wave-run` uses the code reviewers per task, and the code
reviewers, the spec reviewer and the schema reviewer where its "Before an irreversible step" and
"The end of a link" say.

| roster | agents |
|---|---|
| plan reviewers | <architecture reviewer> + <one per layer> |
| code reviewers | <one per layer — e.g. backend, frontend> |
| evidence auditor | <the agent that audits gate claims against the logs> |
| spec reviewer | <the agent that checks the link's diff against the spec; "none" when the profile has no such row> |
| schema reviewer | <the agent that checks a migration's schema; "none" when the profile has no such row> |

## Order of links

| # | plan | branch | what it does | forecast Δ (tasks + close) | tasks |
|---|---|---|---|---|---|
| 1 | `…-<id>.md` | `<branch>` | <one line> | <±n> + <n> | <n> |

**Total: Δ = <±n> + <n>, <n> tasks.**

Why this order: <the dependency that forces each pair, one line each — a path one link
creates and the next consumes, a rule that forbids the reverse direction>.

## Model policy

<Copy the tier table and the reviewer rules verbatim out of this skill's own `SKILL.md`,
step 4. That table is their single source; a second copy here would be the drift this
wave file exists to prevent.>

## Baseline method

Before every link, each suite the wave touches, **in the background, one at a time, each into
its own record in `$R`** (rule 5). The commands are profile § Suites, copied here and nowhere
else in the wave, so no link re-derives them:

```bash
mkdir -p "$R" "$E"      # both paths are in the link prompt; set them again in every shell call
<evidence runner> "$R/base-<suite>.txt" <busy check>            # profile § Evidence tooling, before each suite,
<evidence runner> "$R/base-<suite>.txt" <environment command>   # with the lock already taken
<evidence runner> "$R/base-<suite>.txt" <suite command>
```

With check keys (profile § Evidence tooling), each suite is one call that writes those three
runs and prints its `records.list` line: `<evidence runner> --check <key> "$R/base-<suite>.txt"`.

Every full run of a profile § Suites row is a suite run. Its record is `base-<suite>.txt`,
`link-<suite>.txt` or `close-<suite>.txt`, or, inside a task, `t<n>-<suite>.txt`; a repeat adds a
suffix. An adopted suite has no record of its own here. Each suite run is a `suite <record name> <commit> <suite command>` line in the link's
`records.list` (`suite-red` when its red is known and explained); a record that is reused keeps
its one line.

Each suite runs through the evidence runner (profile § Evidence tooling), so each record
carries the tree its suite ran on. A runner that prints no tree key records
`git rev-parse HEAD`, the tree-key hashes and the porcelain into the same record before and
after each suite, and its key lines join the pattern below. `link-suites.txt` takes these lines from
every suite run's record. The close appends its own, and lists no earlier record again:

```bash
<evidence runner> "$E/link-suites.txt" grep -aHE "^\[evidence-run\]|<the environment lines, profile § Evidence tooling>|<the summary lines profile § Suites names>|EXIT=" "$R/<record>.txt" …
```

The lines with a record's name in front are the suites'. The key, command and `EXIT=` around
them belong to the `grep`.

**Keys.** Every suite record carries the key of its run, from before it and after it:
`git rev-parse HEAD`, `git rev-parse HEAD:<path>` for every tree-key path profile § Suites
names, and the porcelain over those paths.
`wave-harness`'s `evidence-run` writes these lines itself on every run when `harness.toml` lists
the tree-key paths as `[evidence] key_paths`; another runner runs the three commands through
itself. When a record may stand for a run, in this link or from the previous close, is decided
only by `wave-run`, "When a suite need not run again".

`link-suites.txt` is in git because `$R` is local and is deleted one day: the counts stay, and
so do the failure names that the "same failures before and after" claim rests on. It is not
enough to adopt a count, because it has no raw logs.

Record **every summary number profile § Suites names, and `EXIT=`**, per suite — at least the
total, the file count and the failure count. A file that fails does not change the total, so
one number stays green over red gates.

<then profile § Suites' notes, verbatim — the flags a run must carry and why>

The suite must be green at link start. If it is not, do not start: "was green → is green"
stops being evidence. Name the cause and ask.

## Gates this wave moves

| task | gate | form | proof | red text | how it stays silent |
|---|---|---|---|---|---|

This table is the only source of a gate row. A plan, brief or report points here and never
repeats a row. `task` is where the row's red is made: `<link>/T<n>`, several separated by
commas, never empty. `proof` is how it is made: `red-before` (the new test against the unchanged
code, at the task base, before the code), `plant` (a mutation of the finished code; a
browser-suite row names its risk class, `plant: keyboard`, `plant: navigation` or `plant: waits`)
or `mutation` (profile § Mutation's tool over the task's changed files). A red that only the end
of the link can make belongs to its verification task, so that it is audited before the close.
Every row starts with `|`. `wave-prep`'s `gate-rows` prints the rows of a task or a link, and
refuses a table whose rows have no proof; the controller pastes them into every dispatch that
needs them.

Reviewers use their rows as an attention list. One gate file can carry several
independent pins, and a grep for the filename does not prove you found them all.

Rules for every link:
1. Ratchet values are read from the failure, never guessed.
2. Line numbers are re-found by content grep.
3. Quotes inside gates are searched for by content, not by position.
4. Red is read for its cause: the tree is shared, and the failure may not be yours. A planted
   red runs with `EVIDENCE_EXPECT='<the row's red text>'`, and `EXPECT=miss` is a red for
   another reason, whatever its exit. The runner then exits 99, and so does a red text that is
   not a regex; the record's `EXIT=` keeps the command's own code.
5. Records are local; git gets two files per link.
   - **Records.** Every record is a file in `$R`, with the runner's full log
     (`<file>.raw.log`) beside it. A runner that keeps no full log writes the whole output into
     the record. `$R` is empty at link start; a resumed session keeps its records, the baseline
     included. The runner appends, so a repeated run gets a new file name.
   - **Reds.** A planted red has three records: `<red>-diff.txt` (in the tree: the porcelain and
     the minimal mutation diff; in a copy: `diff -ruN` of the whole clean and planted copies,
     exit 1), `<red>-red.txt` (the run) and `<red>-restored.txt` (in the tree: `cmp` and
     `git diff --exit-code`; in a copy: the same `diff`, exit 0). Each clean copy has a `source`
     record of how it was made from its commit, and after its last plant a `clean` record that
     compares it with a second copy of that commit. A red on code not yet fixed has only
     `<red>-red.txt`. The report names them. A red described only in prose is re-produced at
     close. Every red, and every control that must fail, is a line in `records.list`, beside the
     ledger: `<kind> <name> <commit> <text>`, as `wave-run`'s reply contract says. A red that
     proves nothing is listed as `unclaimed`, with its reason.
   - **The cause.** The runner filters test output, so the cause of a red is read in its full
     log. A line of the cause that `<red>-red.txt` lacks gets `<red>-cause.txt`, as the reply
     contract says.
   - **In git.** `$E` gets `reds.txt`, the whole records of every red, its cause and its clean copies, and
     `link-suites.txt` (Baseline method), the tree key, summary lines and `EXIT=` of every
     suite run. A link with no red has no `reds.txt`, and one with no suite run before its close has no
     `link-suites.txt` until then. A third file exists only when the link
     prompt names it. `reds.txt` and a third file are built with `cat`, through the evidence
     runner, over records listed by name, never by a glob: `cat` and `grep` fail on a missing
     record. The records go in the order of `records.list`: `evidence-check files` prints them.
     A build must exit 0. Each build adds its own key, command and `EXIT=`; a record's
     own `EXIT=` is above the build's. No `.raw.log` goes into git. Before building a file
     again that is not committed yet, delete it and its `.raw.log`.
   - **Commits.** There are two. Once every review is settled, with no fix round left, and
     the evidence audit holds on the records in `$R`, the files are built, `evidence-check built`
     exits 0 over them (without the tool, the auditor compares them with their records), and they
     land as `docs(evidence): <link>`; with no file to build, there is no such commit. The
     close appends its
     own records with the same commands, as `docs(evidence): <link> close`: its last commit, so
     that no later commit moves a suite's key. Before it appends, it saves a copy of each
     committed file outside `$E`. A failed append is undone from that copy with plain `cp`.
     `evidence-check built`, called as in `wave-run` and with `--committed <the link's evidence
     commit>` (left out when the link has no such commit), exits 0 before the close commit: that
     commit only adds lines to the files it changes. Nothing else under `$E` is
     committed: no baseline, task or partial commit. A session that stops early leaves its
     records in `$R`.
   - **Until when.** `$R` stays until the next wave's prep, which deletes it only on the
     owner's yes.
6. Every gate check runs through the evidence runner (profile § Evidence tooling), including
   one whose expected output is empty: an empty file cannot tell "nothing printed" from
   "never ran", and `EXIT=` can. A diff that must be empty uses `--exit-code`.
7. An absence check reads revisions, never the working tree, and takes its verdict from an
   exit code: it refuses a path missing at the task commit, runs the base control itself and
   refuses a base with no hit. The base is the link base unless the plan names an in-link
   commit for a reason, and an allowed hit's line number is re-measured at the task commit
   with `git grep -n`, never carried from the plan. A hand-written grep with its own exit
   test is not evidence. The exact command is profile § Evidence tooling.
8. A task that plants a red commits its source first, so the plant's diff shows only the plant
   (`wave-run`'s reply contract). Its records stay in `$R`. A plan step that commits evidence
   is overridden by rule 5. A `red-before` red is the opposite order: the test is written first
   and run at the task base, with the new test as the only change in the tree, before any code;
   its one record is `<red>-red.txt`, keyed to the task base, listed as `base`. A `mutation` row
   has one record of the tool's run at the task's commit, listed as `mutation`.
<then profile § Rules for every link, verbatim, numbered on from 9>

## Do not

- <the neighbouring layer this wave must not touch>
- Fix code as the controller.
- Dispatch two implementers at once.
- Restore a mutation with `git checkout`, `git restore` or `git stash`: the tree is shared,
  and each of them also reverts what is not yours. Save a copy before mutating, restore
  from it with plain `cp` and confirm with `cmp` — or mutate a copy inside the container.
  Never `cp -p`: it brings the old mtime back, and a server that reloads on a newer mtime
  keeps running the mutation while `cmp` and `git diff` read clean.
- Message other sessions, list them or read their logs.
- Break a lock or delete a lock file without the owner's word for that lock.
- File an issue without the owner's decision.
- Push, or open a PR.
```

---

## `docs/superpowers/plans/<wave>-LINK-<id>-PROMPT.md`

Thin. Everything shared lives in `WAVE.md`, and is referenced, not repeated.

```markdown
# Link <id> — start prompt

Paste this whole file as the first message of a fresh session.

Read `docs/superpowers/plans/<wave>-WAVE.md` first — role, adaptations, model policy,
baseline method and the gates lens live there. This file adds only what is specific to
this link.

**Plan:** `docs/superpowers/plans/<wave>-<id>.md` (<n> tasks, counted)
**Branch:** <`<branch>` from a fresh `main`, or `main` in place when profile § Adaptations says so>
**Migration tasks:** <every task that may add or change a migration file, or "none">
**Relay from the previous link:** `docs/superpowers/plans/<wave>-HANDOFF-<id>.md`
**Ledger:** `.superpowers/sdd/<wave>-<id>/progress.md`, with `records.list` beside it
**Local records (`$R`):** `.superpowers/sdd/<wave>/evidence-<id>`
**Evidence in git (`$E`):** `docs/superpowers/plans/evidence/<wave>-<id>`
**Third evidence file:** <name, its records and the reason, as the plan says, or "none">

## Start predicates — all must hold

| predicate | how to check |
|---|---|
| previous link is in `main` | `git merge-base --is-ancestor <prev branch> main`; when links commit on `main` in place: its registry row says `closed`, and `git log -1 --format=%h -- <this link's relay>` prints a commit |
| tree clean | `git status --porcelain` empty |
| `$R` is ignored and empty (a resumed session keeps its records) | `git check-ignore -q "$R/x"` and `git check-ignore -q "$E/x.raw.log"` exit 0 (the second only when the runner keeps a full log); `ls -A "$R"` lists no file, and a missing directory is empty. Check it before the baseline |
| generated mirrors unmodified | `git status --porcelain <mirrors from WAVE.md>` empty |
| no other session holds the lock (when the profile has one) | `<lock> check` exits 0 |
| <link-specific predicate> | <command> |

## Model per task

| task | model | why |
|---|---|---|

## Forecast

| | tasks | close allowance | total |
|---|---|---|---|
| Δ <suite name> | <±n> | <+n> | <±n> |
| Δ <other suite, if the link touches one> | <n> | <+n> | <n> |
| ratchets this link moves | <name>: <from> → <to> | | |

**Tasks** is what the plan's tasks add, counted from the plan. **Close allowance** is what
review fixes, evidence rounds and closing minors add after the tasks — the plan never
contains it, so it is estimated, and written here at prep, before the link starts. Default:
**+50% of the task Δ**, rounded up; the four links of one measured wave came in at +27% to
+109%. Raise it, with one line why, for a link whose plan has no recorded review or whose
tasks carry `opus`.

The report measures each column separately, and the 20% rule applies to each: a task Δ more
than 20% off the tasks forecast, or a close Δ more than 20% over the allowance, is the first
line of the report, not a footnote.

## Permissions

The owner's word, given in advance. `wave-run`, "Permissions in the start prompt", says how a
row is used: one action, one exact object, one condition; any difference cancels it.

| action | exact object | condition | given by the owner |
|---|---|---|---|
| <one action; a deletion is a row of its own> | <the full name or path, never a pattern; for copies of the code, the one directory that holds them all, with a name of its own> | <what must be proven, and how; for copies also the record of `<container exec> mkdir <this exact path>`, exit 0> | <date> |

<"none" instead of the table when the owner gave none>

## Open owner decisions this link inherits

<from the relay, or "none">
```

---

## `.superpowers/sdd/<wave>/wave.md`

Untracked on purpose: it must survive `git switch` between link branches.

```markdown
# Wave registry — <wave>

Base: `<sha>` measured <date>. Suite at base: Tests <n> / Files <n> / failed <n>.

## Links

| link | branch | status | tasks | suite before → after | Δ vs forecast | merged |
|---|---|---|---|---|---|---|
| <id> | <branch> | pending \| running \| closed \| merged | <done>/<total> | <n> → <n> | <±n> vs <±n> | <sha> \| no |

## Deferred minors

| # | from link | what | recommendation | owner's decision |
|---|---|---|---|---|

## Issues filed

| issue | from link | what |
|---|---|---|

## Decisions taken mid-wave

| date | decision | who |
|---|---|---|
```
