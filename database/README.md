# Database

The `rapid` PostgreSQL database schema and the sky-tessellation helpers
the pipeline imports.

- [`schema.sql`](schema.sql): the whole schema (design authority: rapid_docs'
  foundation page): the scientific tables with a job on every row, `datasets`, `runs`, `jobs`,
  `job_inputs`, `official` and the `<table>_official` views. It is applied
  to an empty PostgreSQL 18 database in one run, by CI
  (`database-tests.yml`) and by hand:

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
  | `xsource_scores` | of the same rows, one for each scorer `[difference] scorers` names | a column for each scorer on every row of `xsources.parquet` |
  | `packets` | one row a set: its files and its count | one row an alert: `packets.parquet` (`packets.index_filename`); the alerts: the Avro file |
  | `external` | nothing | `external.parquet` |
  | `forced` | nothing, unless `[packet] forced_in_database` | `forced.parquet` |
  | `job_inputs` | inputs chosen at launch; of the reads, those no other row gives | every read: `reads` in `manifest.json` |

  `set_alerts(sets)` gives a packet set's alerts, trigger and object, from the
  rows that stay (its source set's members and their strengths), so an
  object's and an observation's alert histories are answered without a file.

  No statement of the running pipeline makes a table. Eight tables are each
  divided by sky into 64 pieces, made once by `schema.sql`, where the number is
  one value with its reason: `sources`; `xsources`, of the SFFT difference
  image's SExtractor sources the rows that can trigger an alert or be matched to
  an object; `xsource_scores`, the scores of those made beside RuBR-AT's;
  `objects` and `memberships`, the object catalog of the sources and
  which source belongs to which object; `xobjects` and `xmemberships`, the same
  for the xsources; and `forced`. They are PostgreSQL tables partitioned by hash
  of `cell`:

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
  milliseconds. The divided tables declare no foreign key, though their `job`
  columns name `jobs.id`.
- [`schema.svg`](schema.svg): the schema's entity diagram, every table and
  column with its declared foreign keys (solid) and the references the code
  follows by convention (dashed); a table divided by sky is marked so. `scripts/schema_diagram.py` draws it from
  `schema.sql` through `schema.dot` with Graphviz; a change to `schema.sql`
  reruns it (`tests/unit/test_schema_diagram.py` fails on a stale
  `schema.dot`).
- The dated files (`database/<date>-<name>.sql`) are the rule for incremental
  change: `schema.sql` builds a fresh database whole, and a dated file is the
  one statement that brings a database already holding rows to the same schema.
  Each is applied once, in its name's order, and says in its header what it
  changes, what it needs applied before it and what must not be running
  meanwhile. A dated file is never applied after a fresh `schema.sql` that
  already carries it; it fails there.

  Production's database was made from `schema.sql` on 2026-12-25, so every
  dated file before that day is history there: none has been applied to it and
  none is to be. The next schema change is a new dated file, applied to
  production once, beside the same change to `schema.sql`.

  The earlier files matter only to a database older than they are. Two things
  their names do not say: the 2026-11-04 files apply in the order
  `2026-11-04-a-retire-runs-1-68.sql`, `2026-11-04-sources-children.sql`,
  `2026-11-04-xsources.sql`, `2026-11-04-field-children.sql`,
  `2026-11-04-xobjects.sql`; and no dated file brings a database to the reduced
  tables above (`xsources`, `packets`, `job_inputs`, no `external`) or to the
  tables divided by sky, which only a new database made from `schema.sql` has.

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
  transaction, so a failure leaves the database as it was. Nothing records
  which files a database has taken, so a second application is the file's own
  behaviour: one that only adds missing rows (`2026-11-17-survey-programs.sql`)
  adds none; one that adds a table or a column fails at that statement and
  changes nothing. A person's own database login cannot apply one: it may not
  create in `public`, and a table it owned would lack the grants the
  pipeline's roles get from `postgres`'s default privileges.
- [`queries.sql`](queries.sql): the read queries the official views
  answer: ten on histories, lineage and bindings (packet history three
  ways, lineage up and down) and the team's twelve spatial and status
  shapes, each one named statement with its documented columns, psycopg2
  `%(name)s` parameters.
  `tests/db/test_queries.py` runs every one and checks the spatial ones
  reach their q3c or GIN index.
- `modules/utils/roman_tessellation.py` and
  `modules/utils/roman_tessellation_db.py`: the closed-form Roman sky
  tessellation (`RomanTessellationClosedForm`), imported by
  `rapidpipe.science.spatial` and `rapidpipe.science.load.catalogs` and
  shipped in the pipeline image. No database access.
