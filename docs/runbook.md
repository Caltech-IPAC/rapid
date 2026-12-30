# The SMDC runbook

What an operator does to run the pipeline by hand on RAPID's SMDC
account, and where each step is described in full. Regular operations
need none of it: the duties of `rapidpipe vpo` take new data to finished
products by themselves. The record of how the pipeline was first brought
up at SMDC, with the runs and numbers that proved it, is the file
`docs/foundation-smdc-step.md` at `940e29b5` (`git show
940e29b5:docs/foundation-smdc-step.md`) and its history (`git log --
docs/foundation-smdc-step.md`).

Pages named here without a path are rapid_docs' system pages
(https://roman-rapid.readthedocs.io/en/latest/system/).

## The environment

A run is started from a RAPID host, under the host's own instance role
with no `AWS_PROFILE` set: `run create`, `official change`, an import by
`job local` and `loop` need nothing more. Building or promoting an image
and applying a schema file are an Operator's, by rapid_systems'
`rapidctl`.

```sh
unset AWS_PROFILE            # the host's own instance role
export AWS_REGION=us-east-1 AWS_DEFAULT_REGION=us-east-1   # the catalog store reads the second
export PY=/opt/rapid/conda/envs/rapid/bin/python3
export PYTHONPATH=$PWD       # a checkout of main
export RAPID_PARAMETER_PATH=/rapid/pipeline   # the pipeline's parameter tree
unset PGHOST PGPORT PGDATABASE PGUSER PGPASSWORD
export RAPIDPIPE_OUTPUTS_ROOT=s3://<the scratch bucket>/rapidpipe/<a name of your own>
export RAPIDPIPE_BATCH_JOB_QUEUE=rapid-queue-prompt
rp() { $PY -m rapidpipe.cli.main "$@"; }
```

What each variable is: the tool page, Where it runs. In a shell with
`RAPID_PARAMETER_PATH` exported, the unit suite runs under `env -u
RAPID_PARAMETER_PATH`.

## A new database

rapid_systems makes the database, its roles, their grants and the default
privileges that cover whatever `postgres` creates in it (its README,
Several databases in one server). `database/schema.sql` is then applied
once, as `postgres`, and no dated file after it
([`database/README.md`](../database/README.md)). Check that:

- no table (`relkind` `r`, `p`) of `public` fails
  `has_table_privilege('rapid_pipeline', oid,
  'SELECT,INSERT,UPDATE,DELETE,MAINTAIN')`, and no sequence fails
  `has_sequence_privilege('rapid_pipeline', oid, 'USAGE,SELECT,UPDATE')`;
- `SELECT q3c_version()` answers;
- `rp run show 1` exits 64, "run 1 does not exist": connected, and empty.

A change to a database that holds rows is one dated file, applied once by
`rapidctl db apply` (`database/README.md`).

## The image

`rapidctl pipeline build <sha>`, in a rapid_systems checkout, with the
full 40-character sha of a commit of this repository. It builds the image
on the newest base, runs the consumer gate
([`containers/README.md`](../containers/README.md)), tags the image
`<sha>-<base8>` after the first eight hex of its base image's digest, and
registers the next `rapid-pipeline` revision. It never moves
`rapid-pipeline-production`: only `rapidctl pipeline promote
<sha256:digest>` does, with the digest of an image a scratch run has
checked (README, A production run).

- One build at a time: there is one stack.
- A test submits the revision its own build printed, by number. When two
  builds meet one tag, it is the revision whose image digest the job
  definition shows.
- Earlier revisions stay active, so a run pinned to one survives the next
  build.

## A run

The steps, from the names to closing the test, are the loop page's
Starting a night; the README's A flight program on SMDC is the same for a
flight program, in containers. One dataset name and one live run per
test, and never two loops under one run at once.

The two keys the base settings leave absent come by `--set` at `run
create`: the source root and the reference bound, `[reference.selection]
before_mjd`. A field's reference is built from the frames before the
bound, and the frames at or after it are differenced.

| Data | `before_mjd` | Where it falls |
|---|---|---|
| HLWAS r00342, F087 | 61590.76065 | midway between passes 3 and 4 at pointing `001_0001`, as for every filter of r00342 |
| HLWAS r00342, F106 | 61590.97575 | |
| HLWAS r00342, F129 | 61591.19065 | |
| HLWAS r00342, F146 | 61591.4056 | |
| HLWAS r00342, F158 | 61591.62053 | |
| HLWAS r00342, F184 | 61591.83543 | |
| HLWAS r00342, F213 | 61592.05053 | |
| GBTDS r00340, sample `r00340-gb1` | 61679.1449 | after the first six of nine epochs |
| GBTDS r00340, sample `r00340-gb3` | 61679.1465 | after the first six of nine epochs |
| GBTDS r00340, fake-source lite | 61685.8134 | just before the first exposure of the 10/21/2026 test's window, 61685.8134375 |
| Flight program 1049, F158 WFI02 | 61337.4594 | after the first three of four epochs |
| RimTimSim 2026-06-22 | 61455.3 | after the first ten frames of each filter |
| OpenUniverse TDS, H158 SCA 10 | 62026.3 | after the first six frames |

The settings body is resolved from the checkout and stored at `run
create`, and a job reads that body, never a file, so an edit to an overlay
needs no new image. A run that will also difference in a checkout is
created with `[difference.paths]` and the `sfft_code` of
`[difference.sfft]` set to the checkout's files.

## The stores a job reads

A job contacts no outside host. It reads its ePSF, distortion file, pixel
area maps and kete's kernels from the bucket the parameter
`/rapid/pipeline/s3/catalogs-bucket` names, and two daily duties supply it:
`calibration` (the STScI files the operational CRDS context names, under
`crds/`) and `solar-system` (JPL's orbits for the day, under `ss/`).
`rapidctl vpo rapid status`, on an Operator host, shows both.

- **A psf job or an intake fails naming a file the store lacks.** The file
  belongs to a context the duty does not follow. Run `$PY -m
  rapidpipe.science.catalogs.store sync-crds --dest s3://<the catalogs
  bucket>/crds --context <the context that lists it>` once, and resubmit
  the job.
- **A packet set issued by zero point alone.** Its manifest's
  `packet.calibration.zero_point_only` lists each pixel area map the
  store lacked and the images on it.
- **A packet manifest whose `packet.catalogs.ss.error` is a
  `KernelSetError`** names the file the kernel set lacks or holds altered;
  the set was issued without the solar-system match. A kernel set is
  written once: a new one is a new prefix under `kete/` and a change of
  `[packet] ss_kernels`.
- **A day missing under `ss/`** is left to the next day's pass. JPL is
  asked once a day, and never in a loop by hand.

## The check

After every run, `rp run account --run $RUN` (the loop page, The run's
account). For a closer look at a test run, `$PY scripts/check.py --run
$RUN` runs any of the checks on a sample or in full (the loop page,
Starting a night, step 6).

The full acceptance suite is `scripts/check_run.sh --run $RUN`, for a small
test run only: over 7,091 packet sets it takes about 88 hours. It runs
`inspect_run.py`, then `validate_run.py`, whose header states each of its
checks, then `read_packets.py` on every bound set and
`consume_packets.py`, and prints one CLEAN or FAIL line. The topic keeps 7
days, so a check of it holds only inside them. The contracts behind the
checks are the foundation page's Validation.

A packet set the quality gate holds stays official and unsent. The bounds,
each with what it was read on, are in `[gate]` of
`rapidpipe/settings/base.toml`.

## The exit codes

`loop` and `job local`: the loop page's table, under Starting a night.
Every other command, `job wait` and a job on Batch among them: the tool
page, Exit codes. Batch retries exit 75 and a task that failed to start,
three attempts in all, and nothing else.

## Comparing two runs

Two settings or two differencers are compared on the same bytes: a dataset
of their own, the loop for the PSF and the intake only, and the difference
and packet jobs submitted against the baseline difference job's own
`refimages` and `psfs` rows. `scripts/compare_runs.py --run-a A --run-b B`
prints both runs' measurements per shared epoch and, on an injected
dataset, what each detected per magnitude bin and its false positives.

- Compare pixels, never `diffimages.checksum`: the file carries its job id
  and timestamps, so two jobs' checksums always differ.
- A comparison that asks for equal packets names the instance type of the
  reference job: the compute environments mix processor generations, and at
  an equal reference image an r6i and an m6a gave 180 and 181 packets for
  one epoch. `jobs.instance_type` records it.

## If a step fails

- **Nothing is deleted.** A failed job is read: `rp job show <id>`'s
  `refusal`, then, on Batch, `aws batch describe-jobs` and the job's
  CloudWatch log stream, which holds rapidpipe's INFO lines.
- **A transient failure** is run again: `rp job submit --job <id>
  --job-definition <def>` on Batch, or `rp job run --job <id>` here.
- **A difference that fails** is reproduced in a checkout by `rp job
  local`, under a run created for it (A run, above), in a few minutes.
- **A fault in the code** is fixed by a pull request on `main`, the image
  built for the new commit, and a new run naming that commit, so the run
  and its jobs name the code that ran.
- **A wrong binding** is undone with `rp official undo <group>` (README,
  Taking a run's products out of official).
- **The inputs bucket refuses overwrites and deletes.** A file that went up
  stays, and a second upload's 412 means it is present, not wrong.
- **The database** is backed up by rapid_systems (its README has the
  recovery).
