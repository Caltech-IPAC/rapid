-- The arrivals and status_snapshots tables (rapid_docs operations, the VPO:
-- first draft, 2026-12-05) brought to an existing database, which keeps its
-- rows. schema.sql carries both for a fresh database; this file brings an
-- existing one to it, applied once, in one transaction, as postgres, after
-- 2026-12-04-diffimmeta.sql. It adds two tables and their indexes, which
-- reach the pipeline's roles through the schema's default privileges, and
-- changes no existing table or row. A second application fails at the first
-- statement (the table exists) and changes nothing.

BEGIN;

-- An arrival is one version of one L2 file that RAPID has learned of: the
-- record `rapidpipe vpo run` admits from, written by `rapidpipe arrival scan`
-- (a listing of the source) or from the source's own notice of a write. A row
-- is written once and changed only to name the intake job that claimed it.
-- "Oldest first" is first_seen, the time this row was written, then stem.
CREATE TABLE arrivals (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dataset text NOT NULL REFERENCES datasets (name),
    stem text NOT NULL,                              -- the file's name without its file-kind suffix
    bucket text NOT NULL,                            -- where the source holds it
    key text NOT NULL,
    version text,                                    -- the source's version id; null where the source keeps none
    etag text NOT NULL,                              -- unchanged across versions: a rewrite of the same bytes
    size bigint NOT NULL,
    source_written timestamp with time zone NOT NULL,  -- when the source wrote this version: where the hour starts
    first_seen timestamp with time zone DEFAULT now() NOT NULL,
    seen_by text NOT NULL CHECK (seen_by IN ('scan', 'notice')),
    job bigint REFERENCES jobs (id),                 -- the intake job that claimed it; null while unclaimed
    UNIQUE NULLS NOT DISTINCT (dataset, bucket, key, version, etag)
);

-- Admission's read: the unclaimed, oldest first.
CREATE INDEX arrivals_unclaimed_idx ON arrivals (dataset, first_seen, stem) WHERE job IS NULL;
-- At most one version of a file is ever claimed.
CREATE UNIQUE INDEX arrivals_one_claim_per_file ON arrivals (dataset, stem) WHERE job IS NOT NULL;
CREATE INDEX arrivals_stem_idx ON arrivals (dataset, stem);
CREATE INDEX arrivals_job_idx ON arrivals (job);

-- One row per `rapidpipe status --collect`: what `rapidpipe status` reads.
CREATE TABLE status_snapshots (
    taken timestamp with time zone PRIMARY KEY,      -- when it was collected
    interval_seconds double precision NOT NULL,      -- the collector's cadence: a reader calls it stale past three
    body jsonb NOT NULL                              -- the areas, each with its state, why, since and next
);

COMMIT;
