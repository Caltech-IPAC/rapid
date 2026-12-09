-- An index on job_inputs (job, kind, product), so a lookup of some jobs'
-- inputs of one product reads that product's rows alone, in place of
-- job_inputs_job_idx (job, kind). The packet stage's reference and PSF
-- lookups (JOB_REFERENCES_SQL and IMAGE_PSFS_SQL in
-- rapidpipe/stages/packet.py) name hundreds of difference jobs and one
-- product; on job_inputs_job_idx they plan as an index scan with the product
-- as a filter, so they read every input row those jobs own (3.4 million rows
-- for 600 difference jobs of run 313). job_inputs_job_idx is then dropped:
-- its columns are a prefix of the new index's, which serves every lookup by
-- job or by job and kind, so keeping it only costs its 498 MB (2026-12-09)
-- and one index update on every insert. The file is therefore not purely
-- additive: it drops an index, and keeps every row. schema.sql carries the
-- result for a fresh database; this file brings an existing one to it,
-- applied once, in one transaction, as postgres. A second application fails
-- at the CREATE INDEX (the index exists) and changes nothing.
--
-- The locks: a plain CREATE INDEX holds a SHARE lock on job_inputs until the
-- commit. Reads go on; every write to job_inputs waits for it, and those are
-- a job being recorded (rapidpipe.foundation.bookkeeping.create_job: the
-- loop, reprocess and the import script) and a job publishing. The DROP INDEX
-- then takes an ACCESS EXCLUSIVE lock on job_inputs, which blocks reads too,
-- held to the commit, a moment after the build. So apply it with no run in
-- flight and no loop running. The build reads the whole table once (about 58
-- million rows, 7.5 GB of heap on 2026-12-09) and sorts its keys under
-- maintenance_work_mem. CREATE INDEX CONCURRENTLY (and DROP INDEX
-- CONCURRENTLY) would let the writes go on, but neither can run inside a
-- transaction, and a failure part way leaves an invalid index to drop by
-- hand, against the dated files' rule that a failure leaves the database as
-- it was (database/README.md); with nothing running there are no writes to
-- let through, so the plain statements are the choice. The new index is
-- built before the old one is dropped, so no moment lacks an index on job.

BEGIN;

CREATE INDEX job_inputs_job_product_idx ON job_inputs (job, kind, product);

DROP INDEX job_inputs_job_idx;

COMMIT;
