-- An index on job_inputs (job, kind, product), so a lookup of some jobs'
-- inputs of one product reads that product's rows alone. The packet stage's
-- reference and PSF lookups (JOB_REFERENCES_SQL and IMAGE_PSFS_SQL in
-- rapidpipe/stages/packet.py) name hundreds of difference jobs and one
-- product; on job_inputs_job_idx (job, kind) they plan as an index scan with
-- the product as a filter, so they read every input row those jobs own (3.4
-- million rows for 600 difference jobs of run 313). It only adds
-- an index; job_inputs_job_idx stays. schema.sql carries it for a fresh
-- database; this file brings an existing one to it, applied once, in one
-- transaction, as postgres. A second application fails at the CREATE INDEX
-- (the index exists) and changes nothing.
--
-- The lock: a plain CREATE INDEX holds a SHARE lock on job_inputs until the
-- commit. Reads go on; every write to job_inputs waits for it, and those are
-- a job being recorded (rapidpipe.foundation.bookkeeping.create_job: the
-- loop, reprocess and the import script) and a job publishing. So apply it
-- with no run in flight and no loop running. The build reads the whole table
-- once (about 58 million rows, 7.5 GB of heap on 2026-12-09) and sorts its
-- keys under maintenance_work_mem. CREATE INDEX CONCURRENTLY would let the
-- writes go on, but it cannot run inside a transaction, and a failure part
-- way leaves an invalid index to drop by hand, against the dated files' rule
-- that a failure leaves the database as it was (database/README.md); with
-- nothing running there are no writes to let through, so the plain build is
-- the choice.

BEGIN;

CREATE INDEX job_inputs_job_product_idx ON job_inputs (job, kind, product);

COMMIT;
