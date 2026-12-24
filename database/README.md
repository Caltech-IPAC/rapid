# Database

The `rapid` PostgreSQL database schema and the sky-tessellation helpers
the pipeline imports.

- [`schema.sql`](schema.sql): the foundation schema (foundation plan v5,
  Part 1): the scientific tables with a job on every row, `datasets`, `runs`, `jobs`,
  `job_inputs`, `official` and the `<table>_official` views. It is applied
  to an empty PostgreSQL 18 database in one run, by CI
  (`foundation.yml`) and by hand:

  ```
  psql -v ON_ERROR_STOP=1 -f database/schema.sql
  ```

  It creates the Q3C extension and its indexes when Q3C is installed and
  says so in a NOTICE when it is not, as on a developer's container.

  A row is in the database only if the pipeline or a named query searches
  for it. The rest of what a job made and read is in the files of the attempt
  it published, which its row leads to: `jobs.manifest` names the attempt's
  `prefix` and, under `outputs`, each file, its rows and what the database
  took of it (`rapidpipe.foundation.publish`; read through
  `rapidpipe.foundation.published`).

  | Product | In the database | In files |
  |---|---|---|
  | `xsources` | the rows whose SExtractor `flags` equal `[associate] xsource_flags`, 40 columns | every row and column: `xsources.parquet`, same `xsid` |
  | `packets` | one row a set: its files and its count | one row an alert: `packets.parquet` (`packets.index_filename`); the alerts: the Avro file |
  | `external` | nothing | `external.parquet` |
  | `forced` | nothing, unless `[packet] forced_in_database` | `forced.parquet` |
  | `job_inputs` | inputs chosen at launch; of the reads, those no other row gives | every read: `reads` in `manifest.json` |

  `set_alerts(sets)` gives a packet set's alerts, trigger and object, from the
  rows that stay (its source set's members and their strengths), so an
  object's and an observation's alert histories are answered without a file.

  No statement of the running pipeline makes a table. Seven tables are each
  divided by sky into 64 pieces, made once by `schema.sql`, where the number is
  one value with its reason: `sources`; `xsources`, of `dev`'s table of the SFFT
  difference image's SExtractor sources the rows that can trigger an alert or be
  matched to an object; `objects` and `memberships` (`dev`'s `astroobjects` and
  `merges`); `xobjects` and `xmemberships`, the same for the xsources; and
  `forced`. They are PostgreSQL tables partitioned by hash of `cell`:

  - `cell` is the level-8 HEALPix cell, 13.7 arcminutes across, that holds the
    centre of the row's `field`, so a field's rows are in one piece of each table
    (`rapidpipe.products.spatial.sky_cell`). The publisher sets it.
  - A row of `objects`, `memberships`, `xobjects`, `xmemberships` or `forced` is
    filed under its object's field, so an object and its memberships are in the
    same piece; a source under its own.
  - `jobs.cells` names the cells a job's rows went to, written by the publisher
    with them.

  A query names the table, never a piece. One that gives its cells as values,
  `cell = ANY('{236478,236479}'::integer[])`, opens only their pieces: every
  stage reads so (`tests/db/test_sky_pieces.py` holds each statement to it). One
  that names no cell is right and looks in every piece's index, which costs a few
  milliseconds. The divided tables declare no foreign key; their `job` columns
  name `jobs.id` all the same.
- [`schema.svg`](schema.svg): the schema's entity diagram, every table and
  column with its declared foreign keys (solid) and the references the code
  follows by convention (dashed); a table divided by sky is marked so. `scripts/schema_diagram.py` draws it from
  `schema.sql` through `schema.dot` with Graphviz; a change to `schema.sql`
  reruns it (`tests/unit/test_schema_diagram.py` fails on a stale
  `schema.dot`).
- The dated files (`database/<date>-<name>.sql`), the rule for incremental
  change, as each file's header says: `schema.sql` builds a fresh database
  whole. A dated file is the one granted statement that brought SMDC's
  existing database to it, applied once and recorded in its runbook step
  (`docs/foundation-smdc-step.md`). A dated file is never applied after a
  fresh `schema.sql`; it fails there. The 2026-11-04 files apply in this
  order, which is not their names' order: `2026-11-04-a-retire-runs-1-68.sql`,
  `2026-11-04-sources-children.sql`, `2026-11-04-xsources.sql`,
  `2026-11-04-field-children.sql`, `2026-11-04-xobjects.sql`. SMDC's
  database was recreated from `schema.sql` on 2026-11-14, so the files before
  that date are history; since then the database is brought forward by dated
  files alone, its rows kept (Ben, 2026-11-20), applied in their names' order:
  `2026-11-17-survey-programs.sql`, `2026-11-18-refimmeta.sql`,
  `2026-11-20-exposure-ids.sql` (the last after the other two; it records
  every exposure already stored under the id it has and refuses, changing
  nothing, where it cannot), then `2026-11-20-run-stopped.sql` (three
  nullable columns on `runs`, which `rapidpipe run stop` writes), then
  `2026-11-23-pixel-area-map.sql` (one nullable column on `l2files`,
  which intake writes), then `2026-11-24-datasets.sql` (the `datasets`
  table, every dataset the existing runs name registered in it, then the
  foreign key from `runs.dataset`), then `2026-11-24-psfs-psf-set.sql`
  (`psfs.psf_set`, the reference PSF's set in its key and in
  `psfs_official`'s key match), then `2026-11-30-xsources-shape-and-mjdmid.sql`
  (nine nullable columns on `xsources` and, by inheritance, every child,
  which the difference stage writes, and `mjdmid`, the exposure's
  mid-time, on `l2files`, which intake writes, and on `forced` and every
  child, which the packet stage writes). `2026-12-01-pipeline-role.sql` is
  not a schema change: it renames the pipeline's login
  `rapid_rebuild_pipeline` to `rapid_pipeline` in the adoption window (and
  its rehearsal), dropping the retired login of that name; its header is the
  whole procedure, the secret's commands and the test login included.
  `2026-12-04-diffimmeta.sql` follows (the `diffimmeta` table and
  `diffimmeta_official`, which the difference stage writes; no row
  backfilled), then `2026-12-06-diffimmeta-infobitssci.sql`
  (`registration_offset` renamed `registration_px`, four nullable
  columns of the science image's numbers, and `diffimmeta_official`
  recreated with them), then `2026-12-07-xsources-xfit.sql` (`xfit` and
  `yfit`, the PSF fit's centroid, added to `xsources` and every child,
  `awinworld` and `bwinworld` dropped from both, and `xsources_official`
  recreated), then `2026-12-08-diffimmeta-refpsf.sql` (ten nullable
  columns of the resampled reference's PSF measurement on `diffimmeta`,
  and `diffimmeta_official` recreated with them), then
  `2026-12-09-job-inputs-product-index.sql` (the index
  `job_inputs (job, kind, product)`, built with a SHARE lock that holds
  every write to `job_inputs` until it commits, and `job_inputs_job_idx
  (job, kind)`, its prefix, dropped under a brief ACCESS EXCLUSIVE lock, so
  applied with no run in flight and no loop running; not purely additive,
  it drops an index and keeps every row),
  then `2026-12-09-job-fields-field-index.sql` (an index on
  `job_fields (parent, field, job)` and the functions `field_unseen_rows`,
  `objects_unseen` and `xobjects_unseen`, the publisher's reconcile read by
  founding job; it only adds, it is applied with no run in flight, and the
  release whose publisher calls the functions needs it applied first), then `2026-12-09-forced-aid-pid-index.sql` (`forced`'s
  `(aid)` index replaced by `(aid, pid)` on the parent and every child, for
  the packet stage's reuse read; applied after flight-kepler-9 is deleted,
  while the children are nearly empty, with no packet job running),
  then `2026-12-21-arrivals.sql` (the tables `arrivals`, the VPO's record of
  every delivered L2 version with its mark, which the duty `arrivals`
  fills, and `processing_versions`, the version labels and the current
  marker, empty; it only adds, and is applied to `dev` alone so far),
  then `2026-12-21-admissions.sql` (three columns of `processing_versions`,
  the image, its job definition and the calibration inputs a label binds,
  and the table `admissions`, the duty `products`' record of each admitted
  arrival's state and times; it only adds, and is applied to `dev` alone so far),
  then `2026-12-21-l2files-effective-gain.sql` (`gain_eff` and
  `read_noise_eff`, two nullable columns on `l2files`, which intake writes;
  existing rows stay null; it only adds),
  then `2026-12-24-alert-sends.sql` (the column `processing_versions.topic`,
  where a version label's alerts go, and the table `alert_sends`, the record
  that keeps an image's alerts to one send a topic; it only adds, is safe under
  the image before it, and is applied nowhere yet),
  then `2026-12-24-catalogue-l2-fetches.sql` (the tables `catalogue_l2`, the
  L2 versions the duty `catalogue` has seen, and `fetches`, the duty `fetch`'s
  record, in place of the two Parquet tables the duties read in their store;
  it only adds, goes to the database that holds `arrivals`, is followed once
  by `rapidpipe vpo fill`, and is applied nowhere yet),
  then `2026-12-24-catalogue-l2-made-by.sql` (the columns
  `calibration_software_version` and `crds_context` of `catalogue_l2`, what the
  SOC made each version with; it only adds, rows already there stay null, and
  is applied nowhere yet),
  then `2026-12-24-version-store.sql` (the column `processing_versions.store`,
  the store a version label's products are in; it only adds, goes to the
  database that holds `processing_versions`, and is applied nowhere yet).
  No dated file brings an existing database to the reduced tables above
  (`xsources`, `packets`, `job_inputs`, no `external`) or to the tables divided
  by sky: round 2 of the data
  model is made in a new database, from `schema.sql`.

  Applying one is one command, run by whoever merges the pull request that
  adds it, from an Operator host, with no database login of their own: in a
  rapid_systems checkout,

  ```
  bin/rapidctl db apply rapid <path to the dated file>
  ```

  It pipes the file to `psql -X -v ON_ERROR_STOP=1` as `postgres` on the
  database host, prints psql's output (its first row names the role it ran
  as) and exits 0 only when psql ran the whole file without error
  (rapid_systems' README, "People"). `postgres` owns the schema and every
  table, and its default privileges give `rapid_read` and the pipeline's
  login their grants on what a file creates. "As postgres" in a file's
  header names the role the statements run as, not a person. A file is one
  transaction, so a failure leaves the database as it was. Nothing records which files a database has
  taken but the runbook page, so a second application is the file's own
  behaviour: one that only adds missing rows (`2026-11-17-survey-programs.sql`)
  adds none; one that adds a table or a column fails at that statement and
  changes nothing. A person's own database login cannot apply one: it may not
  create in `public`, and a table it owned would lack the grants the
  pipeline's roles get from `postgres`'s default privileges.
- [`queries.sql`](queries.sql): the read queries the official views
  answer (foundation plan v5, Part 2): the plan's eight (as eleven
  statements: packet history three ways, lineage up and down) and the
  team's twelve spatial and status shapes, each one named statement with
  its documented columns, psycopg2 `%(name)s` parameters.
  `tests/db/test_queries.py` runs every one and checks the spatial ones
  reach their q3c or GIN index.
- `modules/utils/roman_tessellation.py` and
  `modules/utils/roman_tessellation_db.py`: the closed-form Roman sky
  tessellation (`RomanTessellationClosedForm`), imported by
  `rapidpipe.science.spatial` and `rapidpipe.science.load.catalogs` and
  shipped in the pipeline image. No database access.

`dev`'s `schema/`, `scripts/` (including `buildDatabase.sh`), `sims/`,
`config/` and `modules/utils/rapid_db.py` are not carried on this branch:
`schema.sql` supersedes the schema, and nothing here imports the rest.
