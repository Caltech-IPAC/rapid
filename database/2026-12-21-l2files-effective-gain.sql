-- The effective gain and readout noise on l2files (not in dev): gain_eff
-- [e-/DN] and read_noise_eff [e-], which intake derives from the L2 file's
-- own err and variance arrays and also writes into the L2 FITS file as
-- GAINEFF and RDNOIEFF. Nullable with no default, so the table is not
-- rewritten; existing rows stay null (no backfill), as does a row of a file
-- without err and var_poisson, and intake writes them from this file on.
-- The l2files_official view on an existing database keeps the columns it
-- was made with and does not show these; the pipeline reads neither
-- column through it. schema.sql carries the columns for a fresh database;
-- this file brings an existing one to it, applied once, in one transaction,
-- as postgres. A second application fails at the statement (the columns
-- exist) and changes nothing.

BEGIN;

ALTER TABLE l2files
    ADD COLUMN gain_eff real,
    ADD COLUMN read_noise_eff real;

COMMIT;
