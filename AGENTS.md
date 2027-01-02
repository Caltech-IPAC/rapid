# AGENTS.md

Self-contained operating contract for coding agents in the `rapid`
repository, Caltech-IPAC/rapid.

## What this repository is

RAPID (Roman Alerts Promptly from Image Differencing) builds and runs
the pipeline software that finds transients in Roman Space Telescope
images and issues alerts. This repository is **public and portable**.
Never commit account identifiers, account-specific bucket names,
hostnames, or credentials; inject them at deploy time through environment
variables. `scripts/check-public-safety.sh` scans for 12-digit AWS account
numbers (outside a lock file's digests), personal filesystem paths, personal note-taking directories,
the operations database host IP and one public ECR alias. It runs in CI
(`public-safety.yml`) and `.githooks/pre-push`. Before your first push,
install the hook with `git config core.hooksPath .githooks`.

## Design authority

**Design authority** is the readthedocs system pages
(https://roman-rapid.readthedocs.io/en/latest/system/), sourced from
the `rapid_docs` repository's `system/` directory: `foundation.md` (the
schema, runs, jobs, the publisher, official bindings, the verbs and the
thin chain), `specification.md` (requirements), `tool.md` (the command-line
tool), `loop.md`, `datasets.md`, `decisions.md`, `observability.md`
(logging, monitoring, job timing), and per-stage pages; `operations.md`
is a draft proposal, not a ruling.
When a page and code disagree, **correct the page first**; never quietly
patch code around a stale page. README.md gives a longer prose walkthrough
of these rules and the CLI surface. Where they overlap, this file is the
summary and README.md has the detail.

## Branches and pull requests

- `main` is the one long-lived branch. All work lands on it by pull
  request; nobody pushes to it directly.
- `dev` and `commissioning` hold the team's earlier pipeline and are not
  written to.
- Pull requests target `main`. Describe what changed, why, and which
  `rapid_docs` page(s) the PR implements or corrects. Watch CI to green
  before handing back; CI green is the merge gate, never merge a red PR.
  Use rebase merge (squash only when the branch carries a merge commit).
  Agents merge their own PRs on `main` once CI is green, except a PR
  that touches the alert schema files,
  `database/schema.sql` or the shipped settings: that one waits for one
  approval from a person other than whoever launched the agent
  (CONTRIBUTING.md, Review and Acceptance). An agent never merges another
  person's PR.
- People open a PR to `main` and merge it on green CI under the same
  doc-first rule; a PR on those three paths needs one approval from
  another member of the team (CONTRIBUTING.md, Review and Acceptance).
- The approval on those three paths is suspended until 10 January 2027,
  while the team is away before the AAS meeting: until that day such a PR
  merges on green CI like any other (CONTRIBUTING.md, Review and
  Acceptance).

## Repository layout

| Path | Holds |
|---|---|
| `rapidpipe/` | The pipeline package (map below). |
| `rapid_alert_packet/` | The alert reader for consumers outside the pipeline, modelled on Rubin's `lsst.alert.packet` and installable on its own (its own `pyproject.toml`; `fastavro`, `astropy`, `numpy` only, and it imports nothing of `rapidpipe`): `schema/<major>/<minor>/*.avsc`, the alert schema files of every version, written by `rapidpipe.science.alerts.gen_schema`; `Schema` and `SchemaRegistry` (a version by its id, major times 100 plus minor); `serialize_alert` and `deserialize_alert` (a Kafka message's value in the Confluent wire format); `read_cutout`. The pipeline reads its schemas and frames its messages through it. |
| `roman_footprint/` | Where a Roman WFI exposure falls on the sky, for the pipeline's repositories and for anyone outside them; installable on its own (its own `pyproject.toml`; `numpy` only, with `astropy`, `mocpy` and `pyarrow` for a coverage map, and it imports nothing of `rapidpipe`): `detector_corners` (the 18 detectors' corners from a pointing, by `apertures.json`, the detector geometry `make_apertures` writes from pysiaf: a temporary copy, kept until the pipeline environment's pysiaf pin moves from 0.29.0 to 0.30.0 or later, when the package reads pysiaf and the file goes), `v3_position_angle`, `parse_s_region` (the corners in a polygon as MAST writes it), and `space_time_coverage` with `from_exposure_table` (where and when exposures observed, as an IVOA ST-MOC); `python -m roman_footprint coverage` writes a map from a table of MAST's search rows. Nothing in `rapidpipe` imports it yet, and the pipeline image does not carry it. |
| `database/` | `schema.sql` (the whole schema, applied with one `psql -f`), `schema.svg` and `schema.dot` (its entity diagram, drawn by `scripts/schema_diagram.py`), `queries.sql` (the read queries the official views answer, each named, run by `tests/db/test_queries.py`), and `modules/utils/roman_tessellation{,_db}.py` (closed-form sky tessellation, imported by `rapidpipe.science`). |
| `modules/` | Helpers the stages use: `zogy/` and `sfft/` (scripts the difference stage runs from `/code/modules/...`) and `rubrat/` (the RuBR-AT real/bogus classifier: its feature and scoring code, which the difference stage imports, and its training code). |
| `cdf/` | SExtractor/SWarp configuration files the stages read at `/code/cdf`. |
| `c/` | `bkgest`'s source (`c/src/bkgest`) and the two RAPID C libraries it links (`c/common/nan`, `c/common/numericalrecipes`), built into the base image's `rapid-cmodules` RPM from a pinned commit; the pipeline image does not copy `c/`. |
| `containers/` | The pipeline image recipe (`rapid-pipeline/build.sh`, `Containerfile`) and the two gates a build must pass: `import-gate.py` inside the build, and `consumer-gate.py`, which `build.sh` runs on the built image with no network, each real consumer under `strace`, failing the build on any attempt to reach a host outside the loopback (`containers/README.md`). |
| `tests/` | `unit/`, `db/` (with `db/proof/`, the procedure proof's synthetic steps), `cli/`, `support/` (the fake external tools) and `fixtures/<stage>/`. |
| `scripts/` | `check-public-safety.sh`, `read_packets.py` (the packet reader: a packet set's validation report, outside the pipeline), `consume_packets.py` (a run's packet sets read back at their recorded offsets, counted, and one set per field compared byte for byte with the outbox), `import_psf_set.py` (a reference PSF set's directory imported as one `import` job, keys from the file names, bound keys skipped unless `--force`), `schema_diagram.py` (`database/schema.sql` drawn as `database/schema.dot` and, with Graphviz, `schema.svg`; rerun on a schema change), `stream_l2_files.py` (a program's guided WFI L2 files copied from MAST to `<source_root><stem>_cal.asdf`, before any run; `--source-root` is validated by `rapidpipe.products.storage.split_source_root`, as the loop's), `check.py` (the on-request toolbox: any of a run's checks, sampled or in full, under a time budget, each reported passed, sample passed, failed, not completed or not applicable with what it examined), `check_run.sh` (the full acceptance suite, not for production runs: a run's three checks, `validate_run.py`, `read_packets.py` over its bound sets and `consume_packets.py`, and one verdict line), `compute_wfi_zeropoints.py` (each SCA's AB zero point, C and K per filter, outside the pipeline, from the Roman Technical Information Repository's per-SCA effective-area tables and the gain and area references CRDS recommends for a date, the gain divided by `--ipc-factor` (1.10, the factor CRDS photom implies); K is printed beside photom's `photmjsr`; it first checks its data folder against GitHub and CRDS and asks before continuing past anything missing or out of date, `--yes` to continue unasked), `reference_coverage.py` (a run's reference jobs, or a dataset's or a program's official references, as a table, each reference's coverage map beside its full possible depth from the `l2files` corners, and per filter the L2 depth before the bound on the sky with the references outlined; outside the pipeline), `difference_coverage.py` (its companion: per filter, the sky under a difference image filled, each failed difference job's frame outlined in red and the references outlined), `compare_model_uncertainty_with_asdf_err.py` (one L2 `_cal.asdf` file's effective gain and readout noise from its own `data`, `var_poisson` and `err`, computed by `rapidpipe.science.effective_gain`, the file converted by `rapidpipe.science.intake.asdf_to_fits`, the two written into its PRIMARY and SCI headers as `GAINEFF` [e-/DN] and `RDNOIEFF` [e-] (no `GAIN` or `RDNOISE` in it or the reformatted images), and run through `rapidpipe.science.difference.reformat`'s simple-model uncertainty with them, as the intake and difference stages do under the resolved settings (`--settings`, `--overlay`, `--set`), then shown beside the ASDF `err` with their differences plotted, the statistics over the pixels with none of `--dq-bits-to-exclude` set (an integer or pixel-flag names; default every flag, dq = 0); a file whose `meta.cal_step.flux` is COMPLETE is refused unless `--allow-flux-complete`; outside the pipeline) Also: `dev.sh` (a checkout run in a container of the pipeline image) and `rapidconnect` (a laptop's connection to a workstation); `validate_run.py` and `inspect_run.py` (a run's coherence checks, and its quality numbers and gallery), `compare_runs.py` with `drift-spread.toml` (two runs on their shared epochs, and the drift gate's tolerances), `throughput_report.py` (where a run's hours go), `attribution_count.py` (each raw difference detection given a cause) and `run_products_csv.py` (a run's difference images and their product directories as CSV); `injection_catalogue.py` (the synthetic catalogue of a set of L2 files, which `rapidpipe inject` renders), `library_epsf.py` (an empirical ePSF to draw a source with) and `socsims_truth.py` (one simulated dataset's truth table), scored by `completeness.py` (a whole run's rows, read by `rapidpipe.vpo.run_rows`, given to `rapidpipe.science.injection.score`) and `completeness_ou.py`; `delete_dataset.py` (a dataset's rows listed, or removed as one transaction); `check_locked_versions.py` (every package `requirements.txt` names, its installed version against the lock's) and `relock.py` (the Python lock solved again, `python-lock/README.md`). |
| `python-lock/` | The versions the fleet's Python environment holds and CI tests on: the pip and interpreter locks, and what they are solved from beside `requirements.txt` (`python-lock/README.md`). `rapid_systems` builds the `rapid-python` RPM from them. |
| `docs/` | `runbook.md`, the SMDC runbook: what an operator does to run the pipeline by hand. The readthedocs site is built from `rapid_docs`. |

## The `rapidpipe` package map

The distribution is `rapid-pipeline`; the import package is `rapidpipe`
(`pyproject.toml`). `tests/unit/test_dependency_direction.py` enforces a
fixed dependency order across every subpackage and top-level module,
including lazy and relative imports. A unit imports only units strictly
below it in this order:

Leaf modules
(`exitcodes`, `log`: no `rapidpipe` import) <
`products` < `db`, `science` and `foundation` (which do not import one
another) < `stages` < `launch` < `vpo` < `cli`. Stage modules
never import other stage modules.

A failure names the offending edge and file:line. A new edge up the order
is a design question for `foundation.md`, not a test to relax.

| Subpackage | Holds |
|---|---|
| `stages/` | One module per stage. A stage is one function, `run(job: JobContext) -> None`, run by `rapidpipe job local`/`job run`/`job submit`: `import_products` (stage `import`), `intake` (one SOC L2 ASDF file, read anonymously from a public source root when the run says so, refused when its mark as an injected copy is not its dataset's `datasets.injected`, converted into its gzipped FITS, the pixels of `[intake] dq_mask_bits` NaN, with its `exposures` and `l2files` rows, the row's `mjdmid` and the header's `MJD-AVG` the exposure's mid-time, the file's own or the middle of its start and end; under `[pixel_area_map] lookup` the row's `pixel_area_map` and the header's `PAMREF` hold the CRDS name of the file's pixel area map, from the file, else the area store's index (the detector's map that applied at the exposure's start), null and reported unresolved when the index has no such entry; the row's `gain_eff` [e-/DN] and `read_noise_eff` [e-] and the header's `GAINEFF` and `RDNOIEFF` the effective gain and readout noise from the file's own `ERR` and `VAR_POISSON` (`rapidpipe.science.effective_gain`), null and absent when it has none, and no `GAIN` or `RDNOISE` card kept; with `[intake] rederive_wcs` the file's distortion reference is read from the reference store and a missing one fails the job by name), `packet` (alert schema 00.13: Avro packets with three RICE-compressed cutouts, `datasets.injected` of the run's dataset as `injectionVersion`, the trigger's scores by every scorer as `reliabilityScores`, forced photometry and Gaia matches, the object catalog and window read as they stand and recorded, and the packet index; the triggers are the set's xsources, with the xobjects and xmemberships, cut to `[packet] max_alerts` by |S/N|; every flux in nJy, calibrated at assembly by its own image's `l2files.zptmag` and pixel area map, with `zeroPoint` and `pixelAreaFactor` on each record, the tables' fluxes left instrumental) `reference` (the awaicgen coadd of the named `l2files`, with its SExtractor catalog and, under `[reference.psfcat] enabled`, its Photutils PSF-fit catalog made with the reference PSF `[difference] reference_psf` chooses: `refimages`, `refimimages`, `refimcatalogs`, the quality measurements in `refimmeta`, and a measured PSF's 18 `psfs` rows; a status 0 reference is published with its binding refused) `difference` (the subtraction of the named `l2files` row against the named `refimages` row with the science PSF and the reference PSF it measures on the resampled reference: SFFT, always run and the only differencer published, with ZOGY (skipped by `[difference.zogy] run_zogy = false`; its catalogs are diagnostics) and naive beside it: `diffimages`, its `infobitssci` the difference's grade that the quality gate masks, with the quality measurements and the gate's numbers in `diffimmeta`, the `sources` set (SFFT's positive and negative PSF-fit catalogs, scored by the in-process ONNX RuBR-AT classifier, through `[difference.sources_database_prefilter]`, uncapped unless `[difference] max_sources` says otherwise) and the uncapped `xsources` from SFFT's two SExtractor catalogs (through `[difference.xsources_database_prefilter]`, scored the same way, and by each scorer `[difference] scorers` names, none as shipped, into `xsource_scores`); then the association, crossmatch and statistics in one, its sources matched in memory against its dataset's objects of every run in each source's field and its neighbours as it read them, each founding in its own field: `objects` founded here and `memberships`, reconciled at publish; the same over its xsources: `xobjects` and `xmemberships`; with the L2 file's `GAINEFF` and `ERR`, the science uncertainty is the L2 err in DN/s, not the simple model, and every difference uncertainty takes its source variance and the effective gain, else the simple model and `[instrument] sca_gain`; `GAINEFF` [e- per DN/s] and `RDNOIEFF` [e-] in the background-subtracted science image and every difference image, and no `GAIN` or `RDNOISE` in anything published) and `psf` (one filter and SCA's science `psfs` row, reduced from the CRDS ePSF reference the L2 file names, read by name from the reference store; a reference the store lacks fails the job by name). A stage's exit, through `job run`: 0 success, 64 usage, 65 bad/missing input, 70 unclassified error, 75 retryable transient failure. |
| `science/` | Pure algorithms and tool wrappers the stages call (`difference`, `reference`, `intake`, `load`, `crossmatch`, `statistics`, `alerts`, plus `spatial` for HEALPix/tessellation, `references` (the reference store: the pipeline's own write-once copies of the STScI ePSF, pixel area map, distortion and photometric references, the only place a job reads one from; a job never contacts STScI, and a file the store lacks is `MissingReference` by name; the same bucket holds kete's kernel sets under `kete/<set>`, which `alerts.kona` copies to local disk and checks against the set's `SHA256SUMS` before its one `import kete`, so no job lets kete fetch a kernel and a set that is not whole leaves the solar-system match not run, naming the file; `ingest-ss` is the pipeline's only client of JPL, one identified request a day), `crds` (the supply job's side: what the operational CRDS context names of those four kinds and the serial copy of what the store lacks, `python -m rapidpipe.science.catalogs.store sync-crds`, the pipeline's only client of the CRDS server), `inputs` (the calibration inputs a version label's run names under `[calibration]`: which they are, the digest of a prefix's listing and the check an import makes of it), and `catalogs`: the external catalogs' copies, `store` (built once per release by `python -m rapidpipe.science.catalogs.store`: NED's object directory mirrored and re-cut, NED-LVS and Gaia DR3 ingested, or the Gaia layout from one table, and `ingest-ss`, one day of the MPC orbits propagated with kete under the `ss` root) and their cone `readers`; a run's `catalogs` row names a copy's prefix; `alerts.kona` is KONA, the solar-system predictions the packet stage matches from the `ss` day at or before the trigger and the L2 header's ephemeris; `alerts.calibration` is the nJy arithmetic, a zero point's scale and a pixel area map's value at a position; `injection.catalogue` is the synthetic sky of the verification by injected sources: a field's sources drawn from one version file, each part of the sky once, on the first frame given that covers it (`outline`, the sky a frame closes to later draws; `DRAWS`, the versions drawn), and `flux`, the one light curve; `injection.frame` reads the frame to draw on from a kept copy's ASDF tree alone; `injection.render` adds them to a copy of one L2 file, marked with the catalogue version, and gives the truth of every one the image covers; `injection.score` follows every opportunity of an injected run, a source on a frame that covers it, to one outcome, by its change against the reference it was differenced against, a whole run's or one image's, and says what a set of them comes to (`report`); `injection.mark` is the mark an injected copy carries in its ASDF tree and every FITS image made from it carries as `INJECTED`). No stage, `launch` or CLI imports. |
| `products/` | Storage layout (`storage.py`), the one list of the files a job keeps when it is given an expiring root (`stores.py`), the SSM parameter names under the process's environment (`parameters.py`), the difference image's bits and source flags (`diffimage`), `filters`, and `spatial` (the pure HEALPix and tessellation derivations; `science.spatial` re-exports them). |
| `db/` | `connection.py` (one connection from the `PG*` environment, a secret or a parameter tree). |
| `foundation/` | The operations over `database/schema.sql`: `bookkeeping.py` (`create_dataset`, `list_datasets`, `create_run`, which refuses a dataset `datasets` does not hold, `create_job`, `run_show`, `job_show`), `official.py` (`change`, `undo`, `apply`, `Refused`), `publish.py` (`publish`, the manifest format, `PublishError`), `catalog.py` (reconcile at publish: a difference job's founded objects attached to those founded since its read, under the field's lock), `local.py` (`JobContext`, the foundation's stage contract, and `run_job`, one attempt run here and published), `prefix.py` (`get` and `put` for `file://` and `s3://` URLs), `layers.py` (`resolve`: a run's settings body from the base, the dataset overlay or recipe and the `--set`s, with the record of its layers; `differences`: the keys on which two bodies differ, for `run diff`), `publish_kafka.py` (`deliver`, the one send boundary, which a packet job calls for its own set as its last act and which sends an image's alerts to a topic once, by the record `alert_sends`, to the topic its run's version label names or, for a run with no label, its `[kafka]` table's; and `publish`, the sweep of a run's official sets not yet sent there: each message's value the wire header of its schema version and the packet's record, as `rapid_alert_packet` reads it, in gzipped batches; each set stamped `jobs.kafka_published_at` with its acknowledgements' partition and offsets), `stop.py` (`rapidpipe run stop` and `run cleanup`; `stop`: a run recorded as stopped, after which every path that records, submits or starts a job of it refuses, through `bookkeeping.admit`, and its Batch jobs asked to end; `cleanup`: a stopped, ended run's attempt directories that hold no published product listed, and removed only on `--delete`), `loop.py` (one pass of `rapidpipe loop`: the source root's new stems for a selection admitted and every ready job submitted one stage forward, in any order, sending nothing to the topic; SIGUSR1 drains it), `generations.py` (the decisions of the reference rule `[reference.generations] rule = "doubling"`, pure: a tile's passes, the generation due, what an image is searched against, the history differences owed), `account.py` (`rapidpipe run account`, which the loop also prints when it drains: a run's jobs, what each L2 file it took in and each of its differences became, its packet sets' delivery, the catalog matches that did not run for them, its quality medians beside its dataset's earlier runs' and the input versions it saw, from the database alone, with `attention` and `outstanding` and the exit code they give), `reprocess.py` (`rapidpipe reprocess`: one L2 file of a run's dataset, or every one a loop selection admits, processed again, intake, difference and packet in turn or the last two with `--skip-intake`, each job expecting the binding open on its key when it is recorded; many files go stage by stage in chunks under the run's `[batch]` ceilings). Beside them, `attempts.py` (a job's Batch submissions on its row), `gate.py` (the quality gate's grades and answer), `published.py` (the files a published job's row leads to) and `steps.py` (a job's seconds by named step). The verbs in `cli/main.py` wrap them. |
| `launch/` | `__init__.py`: `submit` (a recorded job to AWS Batch as `job run --job <id>`). No retry and no attempt bookkeeping. |
| `vpo/` | The duties of regular operations, one module each (`schedule`, `catalogue`, `fetch`, `injected_copies`, `solar_system`, `calibration`, `arrivals`, `products`, `injected_score`), their table and one-pass machinery (`__init__.py`), what a duty is failing on (`failing.py`), their store (`store.py`), a run's rows and files as the score of injected sources reads them (`run_rows.py`), an environment's own settings (`settings.py`) and the scope record (`scope.py`: which delivered L2 an environment fetches and processes, as named entries in the table `scope_entries`, added and ended by `rapidpipe vpo scope`, which the fetch and arrivals duties read once it has had an entry). |
| `cli/` | The `rapidpipe` command-line tool: `main.py` holds the foundation verbs (`run create`, `run show`, `run diff`, `run stop`, `run cleanup`, `run account`, `job show`, `job local`, `job run`, `job submit`, `job wait`, `official change`, `official undo`, `publish`, `loop`, `reprocess`, `exposure id`, `dataset create`, `dataset list`); `inject.py` holds `inject`, one L2 file's injected copy and its truth, written once, with no run and no database; `vpo.py` holds the `vpo` verbs, the duties of regular operations (`rapidpipe.vpo`); `rapidpipe <verb> --help` is the reference for each, and README.md's The command line lists them. |
| `exitcodes.py` | A bare top-level module, not a subpackage: `ExitCode`, the one exit-code vocabulary, and `ArgumentParser` (parse failures exit 64). Stdlib-only, so every subpackage, `science` included, may import it. |
| `settings/` | `base.toml`, a run's base settings body (`run create`'s default `--settings`), one table per stage (the reference stage's as subtables); `datasets/<dataset>.toml`, one overlay per dataset holding only the keys that differ, each with its measurement (`run create --overlay`, `rapidpipe.foundation.layers`); `injection/catalogue-<version>.toml`, every number of one version of the synthetic catalogue, kept once no longer drawn; `vpo-arrivals.toml` and `vpo-products.toml`, what the duties run with in every environment, and `vpo/<name>.toml`, one environment's own selections, rules and first label (`rapidpipe.vpo.settings`). |

## The schema

`database/schema.sql` is the whole schema, applied to an empty
PostgreSQL 18 database with `psql -v ON_ERROR_STOP=1 -f
database/schema.sql`; it creates the Q3C extension and its indexes when
Q3C is installed and says so in a NOTICE when it is not. The tables that grow
with the sky observed (`sources`, `xsources`, `xsource_scores`, `objects`, `memberships`,
`xobjects`, `xmemberships`, `forced`) are each divided by hash of a sky
cell into a fixed number of pieces made with the schema; no statement of
the pipeline makes a table (`tests/unit/test_sky_cells.py`). Code reads the
table by name and gives its cells as values, which opens only their pieces
(`database/README.md`; `tests/db/test_sky_pieces.py`). The dated files
beside it each brought SMDC's existing database to `schema.sql` once and
are never applied after a fresh one (the rule, and the one command that
applies one: `database/README.md`).

## Tests and CI

A change to behaviour ships with a test of the contract it adds or
changes. A change to database behaviour gets that test in `tests/db`,
not only a mocked `tests/unit` one.

The database suite is the longest wait on every pull request, and it
grew from 66 tests to 415 in two months while the code doubled. A test
is added to `tests/db` or `tests/cli` only when it is worth that wait:

- **What only a database can show.** A constraint, a lock, a race, a
  statement's plan, the rows a duty leaves. Logic that can be handed its
  inputs as values is tested in `tests/unit`, where a test costs under
  0.1 s against 0.35 s here.
- **One contract, by the fields it names.** A test asserts what its
  contract says. It does not compare a whole report dictionary or a line
  of printed text unless that dictionary or line is the contract, as a
  command's output is.
- **A variant only where the code branches.** The same contract on the
  other side, another setting or another lane gets a test of its own
  only where the code takes a different path for it, and the pull
  request names that path.
- **The dearest tests need the most reason.** A test that builds a label
  with both its sides runs real duty passes to do it and costs 1.5 s or
  more (the helper classes `Pairs`, `Sides`, `Scored` and `Tiles`, each
  built on `Lanes`). A new one there, or a new class on top of them,
  says why no cheaper test shows the same thing.
- **A test goes with its contract.** When a contract is removed or
  folded into a broader one, its tests are deleted in the same pull
  request.

A pull request that adds database tests says how many and what they add
to the suite's time: the new tests' seconds beside the total of the same
run, which `--durations=0` prints. Figures from one run compare with
each other; two runs' do not, since the suite's pytest step takes 80 to
150 s on the hosted runner on two workers (81, 83, 114 and 149 s in its
first four runs, 2027-01-02, the first and last on one tree). That range
is a reference, not a limit.

| Suite | Workflow | Runs against |
|---|---|---|
| `tests/unit` | `unit-tests.yml` | No database; `rapidpipe.db`/`rapidpipe.foundation` import `psycopg2` but tests never connect. Run locally: `python -m pytest tests/unit -q` in any interpreter that has `pip install -r requirements.txt pytest`; requirements.txt names what the code needs, as floors (pyproject.toml reads it), and `python-lock/` decides the versions: both test workflows install requirements.txt under its pip lock, the fleet's, on its Python minor, and fail before the tests on any package installed at another version (`.github/actions/locked-python`). To test on those versions locally, add `-c python-lock/requirements-pip-rapid.txt` on that Python. No per-checkout venv is needed or assumed. The workflow runs it on four workers (`-n 4 --dist loadfile`; pytest-xdist, in the lock). |
| `tests/db` | `database-tests.yml` | Real PostgreSQL 18 + Q3C service container, reached by its socket, `schema.sql` applied first: the schema, the publisher, change groups and the procedure proof (`tests/db/proof/`). The workflow runs it on two workers (`-n 2 --dist loadfile`), each in its own copy of the database (`tests/db/conftest.py`, `a_database_for_each_worker`); without `-n` it is one process on the database as it is. Fails, never skips, when `PGHOST` is unset, and refuses, before it connects, a database that is not on a loopback address or a socket (`tests/support/localdb.py`): the tests empty tables. Any throwaway PostgreSQL 18 serves locally. |
| `tests/cli` | `database-tests.yml` | The verbs against the same database: argv in, exit code/stdout/stderr/database state out. |
| none | `container.yml` | Builds `containers/rapid-pipeline` against a public stand-in base image and smoke-tests `--version`, `--help`, the imports of the kept helpers outside `rapidpipe/` and the presence of the `/code` script and config files. Proves the build recipe only, not the production science environment, and is the one build that skips the consumer gate. |
| none | `relock-python.yml` | Weekly or by hand: the Python lock solved again, a changed one proposed as a pull request and merged once `unit-tests` and `database-tests`, dispatched on it, pass (`python-lock/README.md`, "The relock"). |
| none | `public-safety.yml` | `scripts/check-public-safety.sh`, see above. |

The README's Getting started runs in no workflow: it needs the private
pipeline image, and GitHub Actions holds no AWS credential to pull it
(no repository secret names one, and rapid_systems has no GitHub OIDC
federation). A quickstart job waits on a pull route the team grants.

The stages' fake external tools are `tests/support/fakedifftools.py` and
`fakereftools.py`; a stage's real tools run in the image, under a job.

## Settings and secrets

A run's settings body is resolved once, at `run create`, from
`rapidpipe/settings/base.toml`, the dataset's overlay and the
`--set`s (`rapidpipe.foundation.layers`); a key the base lacks is refused.
Algorithm parameters (including random
seeds) belong in settings; deployment locations and credentials never do.

Database credentials reach `rapidpipe.db` only through `PG*` environment
variables or an AWS Secrets Manager secret named by `RAPID_DB_SECRET_ID`,
never as command-line arguments or committed to this repository. Every other
account-specific value the tool reads follows the same rule (`RAPIDPIPE_BATCH_JOB_QUEUE`,
`RAPIDPIPE_OUTPUTS_ROOT_*`, `RAPIDPIPE_CLEANUP_ROLE_ARN`, and siblings
documented in README.md): named environment variables only.

## Output and logging

A command prints only data on stdout. Everything else goes through
`rapidpipe.log` to stderr in one line shape:
`<UTC> <LEVEL> run= attempt= stage= unit= <logger> <message>`.
New subcommands follow this split; commands that output
records should offer `--json`.
`RAPIDPIPE_LOG_LEVEL` sets the level.

The exit-code vocabulary is
`rapidpipe/exitcodes.py` (`ExitCode`); every parser is
`rapidpipe.exitcodes.ArgumentParser`, so a parse failure exits 64. The
table on the `rapid_docs` tool page documents it; do not invent a new
code or a second list.

## Writing conventions

- State what a stage computes, and every change to it, on the relevant
  `rapid_docs` page, not only in a code comment. Readers and future agents
  look first to that page as the design authority.
- A comment or docstring says what the code does now and why; how it came
  to be is git's.
- Rulings (a team decision that changes a contract) are dated and
  attributed on the `rapid_docs` page they affect (for example a
  `decisions.md` line ending "(name, 2026-09-24)"); do not bury a
  ruling in a code comment alone.
- No em dashes in docs or commit messages written for this repository
  (house style; use a comma, colon, or a new sentence instead).
