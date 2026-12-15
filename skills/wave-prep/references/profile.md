# Repo profile template — `.claude/wave-profile.md`

The repo's half of the wave skills. The skills name no toolchain; every value they need from
the repo is a section here, cited as **profile § <section>**. Keep the section names exactly:
the skills look them up by name.

Write only what is true of this repo. A section with nothing to say holds `none`, never a
placeholder: an empty section reads as "not filled in", `none` reads as "checked".

**A check command enters the profile with three recorded runs of its final text**, made
before the line is added:

- **pass:** the good state exits 0;
- **fail:** the failure that the check exists because of, reproduced on a copy, exits non-zero;
- **empty:** nothing to check (no process, no file, no match) exits non-zero.

A check only reads. One that first repairs the state it measures (touches a file, restarts a
server) cannot fail on it. If a run gives the wrong exit, fix the command and repeat all three
runs. One check was added without its fail run, and passed on the very failure its own
paragraph described.

`profile-example.md`, next to this file, is the same template filled in for an invented repo —
read it for the shape a finished profile has.

```markdown
# Wave profile — <repo>

Read by `wave-prep`, `wave-run` and `wave-close`. The repo's facts, not a wave's: a lesson
goes here only when it is about this repo's stack.

## Suites

One row per suite. The commands are copied into each WAVE's Baseline method. The paths and the
last column decide when a record may stand for a run (`wave-run`, "When a suite need not run
again"). Write each path as `HEAD:<path>`, and the whole tree as `HEAD:./`: `evidence-check
--path` takes both forms. **List every file outside the suite's own layer that its tests open**: search them for
reads that leave their layer, such as lockfiles, generated clients, deployment files and CI
workflows. A path too many costs a run; a path too few hides a failure.

| suite | command | summary lines to record | tree-key paths | reuse |
|---|---|---|---|---|
| <name> | `<exact command>`, or the key of its check | <e.g. `Tests`, `Test Files`, `failed`> | `<paths whose tree hash moves this suite>` | <`yes`; `same UTC day`, when any test reads the real date; or `never`, when it needs a live server, a browser or data that changes> |

<Notes a run must respect, with the reason for each: flags that are not optional, suites that
must never run together on this host, settings that turn a warning into a failure.>

## Generated mirrors

<Tracked files a tool rewrites — API client, lockfile, schema dump — or `none`.>

## Reviewers

| roster | agents |
|---|---|
| plan reviewers | <architecture reviewer> + <one per layer> |
| code reviewers | <layer → agent, one row each, e.g. `src/server/` → backend-code-reviewer; `standards-reviewer` for a layer with no reviewer of its own> |
| evidence auditor | <usually gate-evidence-auditor> |
| spec reviewer | <usually spec-reviewer, or "none"> |
| schema reviewer | <the agent that checks a migration's schema before it is frozen, or "none"> |

## Evidence tooling

- **Evidence runner:** `<command> <file> <cmd…>` — writes the command line, the output and an
  `EXIT=` printed by its own shell into `<file>`. `none` means the skills' fallback.
- **Absence check:** `<command and flags>` — reads revisions, runs its own base control, and
  its exit is the verdict. `none` means every absence claim is argued by hand and audited.
- **Suite summary:** `<command>`, if the repo has one, or `none`.
- **Evidence check:** `evidence-check` (wave-harness), or `none`: then the comparisons are made
  by hand and audited.
- **Environment:** `<command>` — prints everything a suite depends on that git does not hold:
  each container's image and id, the installed packages when they come from a mount, the
  database server. Its output must be the same for the same environment. Also the pattern of
  its lines for `link-suites.txt`. Never print a secret or a whole environment.
- **Busy check:** `<command>` — exits 0 when nothing else runs, 1 when something does, 2 when it
  cannot tell. It also asks the lock, and an unreadable lock is never free. It runs before each
  suite and each plant. Or `none`.
- **Checks:** the keys of `[evidence.checks]` in `.claude/harness.toml` (wave-harness), or
  `none`. Each key holds a command as it must run (`argv`), with `files = "<dir>"` when it takes
  paths under that directory and `suite = true` for a suite. `[evidence] busy_check` and
  `environment` are the two commands above, and `checked_programs` the programs that run only
  through a key. With checks, § Suites and § Reply contract name keys, and the commands live in
  the table alone.
- **Residue sweep:** `residue-sweep` (wave-harness), with `[residue] exclude` (paths of dated
  records, never searched) and `python_roots` in `.claude/harness.toml`, or `none`. A task that
  deletes runs it after its commit, as § Suites' notes say.
- **Plant tool:** `evidence-plant` (wave-harness), which runs each plant in one fixed order and
  writes records that `evidence-check reds` accepts, or `none`: then plants follow the manual
  steps of `wave-run`'s reply contract.
- **Lock:** `wave-lock` (wave-harness), with `[lock] path` in the main tree's `harness.toml` in
  an ignored directory, or `none`.
- **Code copy:** the source command, which makes a clean copy from tracked files only, in a new
  directory (`bash -c "set -o pipefail; git archive <full commit> | <container exec> sh -c 'mkdir
  <clean> && tar -x -C <clean>'"`), and the exact form of a test command in a copy: its working
  directory, its import path and a test database address of its own. Say which tests use a shared
  server all the same: a copy for those needs the owner's word. Or `none`: then every copy does.
  With check keys, name the key whose `argv` holds `{copy}`: a run in a copy that is not a plant
  goes through it.

## Reply contract

Lines appended verbatim to every implementer dispatch, after the generic lint line. Each is a
command with its exact form, e.g.:

    Before every commit run `<evidence runner> <file> <linter> <files>` and `<evidence runner> <file> <type-check>`.
    Run a spec under its own project/config: <how this repo's test runner selects one>.

Under the block, one paragraph per line saying which failure it exists because of. A check
line's paragraph ends with its three runs:

    Runs: pass <how> EXIT=0 · fail <the failure, reproduced> EXIT=<n> · empty <what was missing> EXIT=<n>

## Run notes

<Every service that applies pending migrations when it starts, or "none", with the commands that
start it, a read-only command that shows whether a migration is pending without starting it, and
one that works while it is stopped and shows whether the migration files changed since: until a new migration's step, nothing may start it (`wave-run`, "Before an irreversible step").
When the repo has a migration hold, also the commands that make and remove it, the check that it
works in what is running now, what it does not stop, and a read-only command that lists every
pending migration, not only whether there is one.>

<Traps of this stack that make a targeted run read green while running nothing — how a name
filter is parsed, which flag selects nothing, which output is coloured and breaks a grep.
One bullet each, with the measurement.>

## Mutation

<The mutation-testing command for the unit suite, scoped to the files a task changed: its exact
form, how `--mutate` takes the files of `git diff --name-only <task base>..HEAD` (production
files only, never tests), where its incremental file and report live (both ignored by git), and
the file whose report `evidence-check mutation` reads. Or `none`: then every unit gate is a
red-before or a hand plant.>

## Cross-file index

<The index that answers "who reads, calls or imports this" without a grep: its path per layer,
a read-only freshness check that compares it with the last commit touching a set of paths, and
the command that refreshes it. Or `none`.>

## Gate roster

The commands `wave-prep` runs to list every gate file for its judgment subagents:

    ls <lint/guard test directories>
    cat <import/boundary contract config>

## Prep checks

<Checks `wave-prep` step 6 runs against every plan beyond the generic ones — e.g. where route
names resolve, which container's grep lacks which flags.>

## Adaptations

<Lines copied into each WAVE's "Repo adaptations": worktree or branch in place, whether the
tree is shared, branch prefix.>

## Rules for every link

<Rules appended to the WAVE's numbered list, after the generic eight — e.g. a gate that never
counts as moved for a reason specific to how it is written.>

## Close report

| line | command |
|---|---|
| LINT | `<lint command>` |
| boundaries | `<rule, or none>` |
| TYPES | `<type-check command, or none>` |
| CI | `<ci command>` |
```
