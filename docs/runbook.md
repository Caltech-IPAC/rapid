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

What each variable is: the tool page, Where it runs. A command that needs
its environment and finds no `RAPID_PARAMETER_PATH` exits 64: none is
assumed.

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
area maps, photometric reference (the render of an injected copy) and
kete's kernels from the bucket the parameter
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

## The scope: adding and ending a field

Which delivered L2 production fetches and processes is its scope record,
named entries in the pipeline database (`rapidpipe/vpo/scope.py`): a
field is added or ended by a command, with no pull request, image or
promotion. A `vpo` verb is run where the duties run, in production's
image on the admin host, with the environment the duties are given
(rapid_systems' README, `rapidctl run`); `vpo` below stands for that.

```sh
vpo scope show                      # what the duties work from, and the entries in force, in order, each with the arrivals it governs now
vpo scope add cosmos --mark process --program 1049 --program 1091 --program 1095 \
    --exposure-type WFI_IMAGE --exposure-start-after 2026-11-28T18:55:00 \
    --why "the COSMOS field's sky images since the November pause" --dry
vpo scope end cosmos --why "its visits are over" --dry
```

- **An entry** is a name, a mark (`process` or `hold`) and one set of
  conditions: `--program`, `--filter`, `--detector`, `--exposure-type`
  (each repeated for more values) and `--exposure-start-after`,
  `--exposure-start-before` or `--exposure-start-at-or-before` (UTC). The
  fetch duty keeps every version the conditions of a process entry match;
  the arrivals duty marks an arrival by the first entry, in order, whose
  conditions match, and a process entry marks only a file set's first
  version with a kept copy. A hold entry changes marks and not the fetch.
- **Read the dry run first.** `--dry` changes nothing and prints what the
  add prints: `governs`, the arrivals already delivered that the entry
  would govern, by their present mark and rule; `fetch`, the versions it
  would take that are not kept, with an estimate of their size from the
  copies kept so far (the catalogue lists no size, so `bytes` is
  `unknown`); and `no_end`, true when no upper bound on the exposure's
  start is given, so that later arrivals join it.
- **Order.** A new entry is read last. A hold meant to take arrivals from
  a process entry is added with `--before` that entry; a dry run whose
  `governs` counts nothing says another entry is read first.
- **When it holds.** At each duty's next pass, five minutes at most: the
  fetch duty's for what is kept, the arrivals duty's for the marks. A hold
  stops new admissions once the arrivals duty has next marked.
- **A change** is an end and an add: an entry is never edited, and an
  ended one stays in the record with who ended it, when and why (`vpo
  scope show --all`). Ending an entry deletes no kept copy.
- **The record or the settings file.** The fetch and arrivals duties work
  from the record once it has had an entry, and until then from the
  environment's settings file (`rapidpipe/settings/vpo/<name>.toml`).
  Each says which in its line, so `vpo status` shows `scope=record` or
  `scope=file` on both, and `vpo scope show` says which the next pass
  will. The file is never read again: with every entry ended the scope is
  empty, nothing is fetched and no entry marks anything; the shipped
  rules still mark, so a first version whose copy is kept stays
  `process`, and a field is stopped by a hold entry, not by ending its
  own.
- **A hold and work already admitted.** A hold stops admissions. An
  arrival already admitted to a label finishes there, and a job of it
  that failed for a passing cause is still tried once more.

**The seed, once an environment.** While the record has never had an
entry, a first `vpo scope add` would replace the settings file whole, so
it is refused where that file chooses data. `vpo scope seed --why "..."
--dry` writes the file into the record instead: each rule as an entry of
its name and date, each selection no rule has as an entry of the
selection's name. Its line compares the two readers on the catalogue,
the kept copies and the stored marks: `fetch`, the versions each takes,
with `would_take` and `would_leave`, which must be empty; `marks`, the
arrivals the record would mark otherwise, where
`take_their_entrys_name` lists those of a selection that had no rule
(they take the entry's name, its date and a new marking time, their mark
unchanged) and `other` must be empty. A seed with anything under
`would_take`, `would_leave` or `other` says `refused` and writes
nothing. A file one set of conditions cannot say (`dev`'s, whose live
selection ends where its rule does not) is refused, and that
environment stays on its file.

**A field whose files are already delivered** (the dry run's
`already_delivered` is not zero). Its copies are kept over several fetch
passes and marked as they appear, so the products duty, left running,
admits the field a part at a time and builds references from each part.
To admit it in one pass:

1. `vpo pause products --why "adding <field>"`.
2. `vpo scope add <field> ... --why ...`, after its dry run.
3. Wait until its files are kept and marked: in `vpo scope show` the
   entry's `governs_now` reaches the dry run's `already_delivered` as
   `process`, less any version the fetch duty records missing at source
   (`vpo status`, the fetch duty's backlog and what it is failing on).
4. `vpo resume products`. Its next pass admits the field, up to
   `admit_per_pass`; a larger field takes that many a pass.

Nothing else waits meanwhile but new arrivals of the other entries, which
are fetched and marked as ever and admitted at the resume.

## The labels: a candidate, or another image for a label

A label is one version of the processing: an image, a settings body and
calibration inputs, with a run, a store and a topic of its own
(`rapidpipe/vpo/products.py`). A change to the calculation a job performs
is a new label, made beside the current one and moved to: `vpo candidate`,
`vpo approve`, then `vpo current` or `vpo retire`. A new image that leaves
the calculation as it is needs no new label:

```sh
vpo image v2 --image production --dry \
    --why "the same calculation: the two commits between the images change an upload's retry and a log line, read by <who>"
```

- **When it is used.** The new image changes how a job runs and not what
  it computes: an upload, a retry, a log line. Later jobs of the label run
  on the new image; its run, store, topic, settings, calibration inputs
  and references stay, nothing is made again, and no image is sent to the
  topic twice.
- **When a candidate is owed instead.** The operator cannot declare the
  calculation unchanged; or a setting or a calibration input is to
  change, which this command never does.
- **Equivalence is the operator's declaration**, the command's `--why`,
  which says what it rests on and is kept on the label with who, when and
  the image replaced. Nothing checks it. A wrong one mixes two
  calculations in one label, told apart afterwards by each job's
  `image_digest`.
- **Two kinds of evidence are open to the operator, and neither is owed.**
  Reading the difference between the two images' commits: the code a job
  runs, `rapidpipe/settings/base.toml` and `python-lock/`. And
  `scripts/compare_runs.py` on the science set, run at both images: it
  judges the scorecard's columns on 432 images, so it can show a
  declaration wrong and cannot show one right.
- **It is refused** while a pass runs, for the image the label has
  already, and for an image not known to read the kept copies the label
  notes or its second root, naming which. The image known to read both is
  the one the command runs in, so promote first and then run it with
  `--image production`. No other test of the image is made: whether an
  older one honours the calibration inputs the label names is part of the
  declaration.
- **Read `--dry` first**: the image, its commit and the image it would
  replace. Promoting an image changes the duties' code and no label.

### A label that builds its references in generations

```sh
vpo candidate LABEL --store STORE --injected 2 --image production \
    --set 'reference.generations.rule="doubling"' --why "..." --dry
```

- **The rule.** A tile's reference is rebuilt from its first 1, 2, 4, 8
  passes in turn, and an image is searched only against passes that ended
  before its own began (`rapidpipe/foundation/generations.py`). A label
  made without the `--set` copies the current label's value, which is
  `once` where its settings lack the key.
- **The image.** Give `--image production`: a candidate otherwise takes
  the current label's image, which may be older than the rule.
- **An image can end `not searched`,** with the reason: no earlier pass,
  the reference made of its earlier passes is short of coverage, or, at a
  label made with `difference.reference_covered_fraction_min`, its reference
  covers too little of its frame. It has no
  packets and is not in the backlog. An earlier pass taken in later can
  still give it a search, until its history is made.
- **`vpo status`** adds `images` (searched, waiting, not searched by
  reason) and `history` (owed, in work, failed). History differences remake
  each image against the tile's newest reference; they make no alerts and
  change no image's state. The label has no work left when `admitted`,
  `waiting` and `working` are 0 and `owed` equals `failed`, on both sides.
- **The injected side** builds the delivered side's generations from the
  same frames, and searches each image against the one its delivered twin
  is searched against.
- **A replay's clock.** At a label made with
  `--set reference.generations.replay_step_days=1.0`, which works its images
  in the order they were taken, `vpo status` gives `replay` on the products
  line, for the delivered side and under `injected`:
  - `clock`: where the replay stands, an MJD, always the end of a step
    (`date -u -d '1858-11-17 UTC + 61002 days'` for its date). It is null
    until the first intakes are all in, and then every image taken in counts
    as after it. The injected side shows the delivered side's. Its own
    clock, which makes its work keep the delivered side's order and never
    passes the delivered side's, is in its jobs' scopes and not on the line:
    an image between the two clocks is `working` or `waiting` on its
    reference.
  - `present`: true once the clock has reached the time now, and the replay
    is over.
  - `after`: how many of the side's images were taken at or after the clock.
    Each is `waiting`, with the reason `taken after the replay's clock`, and
    is under `clock` in `waiting_on`, not under `reference`. An image not
    taken in yet has no time and is not among them.

  With `--set reference.generations.replay_areas=true` as well, the label keeps
  a clock for each sky area, so that sky which shares nothing is worked at the
  same time. The three figures keep their names:
  - `clock`: the earliest clock still behind the time now. Other areas may be
    far past it.
  - `present`: true only once every area's clock has reached the time now, so
    it still says that the replay is over.
  - `after`: how many of the side's images wait for the clock of their own
    area. An image can be past its own while `clock` is earlier than the image,
    so no image's state can be told from `clock`.

  While `after` falls from one reading to the next the replay is going on.
  While it stands still, what holds the clock is before it: `working`, an
  intake still to come, or `history` in work.
- **The injected side from the second pass only.** Add
  `--set reference.generations.injected_at_second_pass=true`. A synthetic
  source is scored only on a searched image, and a tile seen once has none,
  so nothing is copied there. Once the products pass finds a second pass on a
  tile (at a replaying label, once the clock of its own area reaches it),
  every image of the tile so far is owed an injected copy, and so is every
  frame of its references, a neighbouring tile's included; later images of the
  tile follow as they are taken in. Off, every admitted image is owed one.
- **`no injected side`** counts the admitted images that have none, in three
  places, each only when there are any. They are in no backlog and no
  injected work or score waits for them. The count falls as second passes
  come.
  - `vpo status`, `products`: among the `states` under `injected`. There
    `not admitted` is then only the images whose copy is owed and not made.
  - `vpo status`, `injected-copies`: the same over every open label of a
    catalogue version, an image counting only when none of them owes it a
    copy; so beside a label without the setting it can be lower or absent.
  - `vpo score LABEL`: in the `pairs` line, apart from `in work`.

  An image whose delivered intake failed is on no tile and is counted here
  too: its failure shows on the delivered side.
- **Reading `vpo score`.** A pair not searched on either side is in no
  rate. The total does count sources on the part of an image its reference
  does not cover (the row `change not known`), so it is not comparable with
  a label's at `once` unless those are left out.

## The products duty's passes, and Spot

- **The period.** The duty `products` comes round every 60 seconds, the
  timer's own step (`rapidpipe/vpo/__init__.py`). A pass with nothing to
  submit takes about 12 seconds; one that submits thousands of jobs takes
  minutes. Passes never overlap: after a long one the next starts within a
  minute of its end. The duty needs attention 15 minutes after the start of
  its last pass that worked.
- **A command on a label is refused while a pass runs.** Ask again, or while a
  large label keeps the passes back to back, `vpo pause products --why
  "..."`, let the pass end, run the command, `vpo resume products`.
- **Spot for bulk work.** In every lane, a stage's jobs go to the Spot queue
  while more than `backlog` of them are still to submit, those put off for
  want of room included, and the rest on demand. So a lane far behind runs on
  Spot but for each stage's last jobs, and one that has caught up runs on
  demand. The queue and the backlog are `[batch.spot]` of
  `rapidpipe/settings/vpo-products.toml`; a label whose own run has that
  table (`vpo candidate --set batch.spot.queue=... --set
  batch.spot.backlog=...`) goes by its own. The shipped table is read by the
  duties' image, so a change is in force once that image is promoted, for
  every label at once.
- **A reclaimed job** is submitted once more, on demand, by the next pass. So
  is one that failed on Spot for any other cause, but a refusal for coverage.
  If it fails again, its image has failed, and a person reads the cause.
- **How a reclaim reads in `vpo status`, `products`**, in each lane's figures
  (the label's own, and those under `candidate` and `injected`):
  - `spot`: `submitted`, the jobs this pass sent to Spot first; `reclaims`,
    the Spot jobs it found reclaimed; and under `run` the run's totals,
    `submissions` by queue, `reclaims` and `lost_job_hours` (the hours of every
    submission that did not publish, whatever its queue). A lane that gave
    the planner nothing to do in the pass has no `spot`.
  - `retried`: the job, with the cause `Batch FAILED: Host EC2 (instance
    ...) terminated.` and `tries` 0.
  - `refused`: a job whose second submission Batch did not take.
- **Nothing starts on Spot.** A Spot job waits in the queue for as long as no
  capacity comes: nothing moves it to the other queue unless the run's
  `[batch.spot]` has a `hedge_factor`. `outstanding` then stands still while
  `submitted` is 0.

## Injected copies

A label may name a version of the synthetic catalogue: `vpo candidate
LABEL --store STORE --injected 2 --why "..."`. A candidate made without the
option takes the current label's, and `--injected none` takes none. For
every arrival admitted at such a label (from a tile's second pass only, at
a label made so, above) the duty `injected-copies` keeps the
delivered file with that version's sources rendered in, and its truth, under
`injected/<version>/` of the `other-kept` store
(`rapidpipe/vpo/injected_copies.py`). They are supply: retiring the label
ends the work and leaves the copies.

Such a label is made with an injected side: a second run on its one row
(`injected_run`), on the dataset `LABEL+injected`, which carries the
catalogue version, with the label's image, settings and calibration inputs.
Its products go to `other-kept` for a label in `flight-kept` and to
`other-expiring` for one in `flight-expiring`; a label in an `other` store
may name no version. Every `vpo` command on the label is on both, and `vpo
retry` takes either run. Nothing of the injected side is sent to a topic.
The products pass works it after both labels' own work, in the room the
label's own jobs left under `max_outstanding`: each admitted image once its
copy is recorded, and each reference once the label's own is official, from
the same frames. `vpo status` gives its figures under `injected`, with an
`error` there when its work could not go on; the label's own go on. A
dataset made by hand from injected copies must be given the same mark:
`rapidpipe dataset create ... --injected VERSION`.

- **The score.** The duty `injected-score` (group `watch`) scores each pair
  of images, delivered and injected, once both have ended, and again when a
  failed one tried again ends (`rapidpipe/vpo/injected_score.py`).
  `rapidpipe vpo score LABEL` prints what a label's scores say: what share of
  the synthetic sources was recovered, by kind, placement and brightness,
  with no cut and at the real-bogus cuts that leave the delivered side 100
  and 10 alerts an image. `vpo current` prints the same for the new label and
  the old one. It is a reading, not a gate. A pair is `unpaired`, and in no
  rate, when its delivered image failed.
- **What it is doing.** `vpo status`: `rendering`, `waiting` (the archive
  holds no source catalogue of the frame, or was not asked for it in this
  pass) and what is failing. Each arrival's state and reason are its row of
  `injected_copies`.
- **The archive refuses or does not answer.** The frame's source catalogue
  is asked for once more at once; refused again, the frame is counted under
  `failing` and asked for an hour later. The pass goes on to other frames,
  and stops asking after three such frames in a row. `requests_failed`
  counts every request that failed in the pass, those answered at the second
  ask included. A refusal by the archive's bucket says how old its signed
  link was and the lifetime it was given: an age near the lifetime means the
  archive handed out a link about to end.
- **A failed render** is submitted again an hour later by itself. Its row's
  `batch_job_id` names the Batch job, whose log says what `rapidpipe inject`
  refused.
- **Another draw or another render** of the same sky is another catalogue
  version. A copy, its truth and the sources drawn on a frame are written
  once and never replaced.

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
