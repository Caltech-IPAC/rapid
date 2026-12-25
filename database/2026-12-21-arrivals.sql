-- The VPO's record of arrivals and the versions of the processing
-- (rapidpipe.vpo.arrivals, keep-current-record task 2): the tables arrivals
-- and processing_versions with their indexes. schema.sql carries them for a
-- fresh database; this file brings an existing one to it, applied once, in one
-- transaction, as postgres. It only adds two tables, which reach the
-- pipeline's roles through the schema's default privileges; no existing table
-- or row changes. The duty arrivals fills arrivals on its first pass;
-- processing_versions starts empty.

BEGIN;

-- The VPO's record of arrivals (rapidpipe.vpo.arrivals): one row per delivered
-- L2 version the catalogue lists, keyed by file set and the SOC's file date of
-- the row that started the delivery, with its kept copy and its mark, process
-- or hold, set by a named, dated rule of rapidpipe/settings/vpo-arrivals.toml.
-- Written by the duty arrivals alone; a pass updates only catalogue_rows,
-- kept_url and the mark's four columns of a recorded row.
CREATE TABLE arrivals (
    file_set text NOT NULL,                          -- the catalogue's fileSetName, a job scope's file
    delivered timestamp NOT NULL,                    -- the SOC's file date (UTC) of the row that started it
    catalogue_rows smallint NOT NULL,                -- catalogue rows that are this delivery
    program integer,
    filter text,
    detector smallint,
    exposure_type text,
    exposure_start timestamp,                        -- UTC
    first_seen timestamp with time zone NOT NULL,    -- RAPID's first sight; the first poll's time when baseline
    baseline boolean NOT NULL,                       -- seen in the catalogue's first poll: no receipt time known
    kept_url text,                                   -- the fetch duty's kept copy, or null
    mark text NOT NULL CHECK (mark IN ('process', 'hold')),
    rule text NOT NULL,                              -- the rule that set the mark
    rule_date date NOT NULL,                         -- that rule's own date
    marked_at timestamp with time zone NOT NULL,     -- when the mark was last set
    approved_for text[] DEFAULT '{}' NOT NULL,       -- version labels a person approved it for
    recorded_at timestamp with time zone DEFAULT now() NOT NULL,
    PRIMARY KEY (file_set, delivered)
);

CREATE INDEX arrivals_mark_idx ON arrivals (mark, rule);
CREATE INDEX arrivals_program_filter_idx ON arrivals (program, filter);
CREATE INDEX arrivals_exposure_start_idx ON arrivals (exposure_start);

-- Versions of the processing: a label, a person's name for one version, and
-- the one run that makes its products (the run pins revision and settings).
-- current_since set and retired_at null is the current marker; both null is
-- the candidate; at most one of each. Written by people, no command yet.
CREATE TABLE processing_versions (
    label text PRIMARY KEY,
    run bigint NOT NULL UNIQUE REFERENCES runs (id),
    made_at timestamp with time zone DEFAULT now() NOT NULL,
    made_by text NOT NULL,
    why text NOT NULL,
    current_since timestamp with time zone,
    retired_at timestamp with time zone
);

CREATE UNIQUE INDEX processing_versions_one_current ON processing_versions ((true))
    WHERE current_since IS NOT NULL AND retired_at IS NULL;
CREATE UNIQUE INDEX processing_versions_one_candidate ON processing_versions ((true))
    WHERE current_since IS NULL AND retired_at IS NULL;

COMMIT;
