-- A label's injected side (rapidpipe.vpo.products, "The injected side";
-- twin-label task 2): the mark datasets.injected, the second run
-- processing_versions.injected_run, and where an injected image's state is
-- kept, the injected_ columns of admissions. schema.sql carries them for a
-- fresh database; this file brings an existing one to it, applied once, in one
-- transaction, as postgres. It adds null columns and their constraints, which
-- change no stored row, and makes one change to rows that exist: the mark on
-- the four datasets that were made by hand from injected copies before the
-- column was there. It needs 2026-12-31-injected-copies.sql applied before it,
-- and nothing need stop meanwhile. An image that reads the columns (this
-- change's and later) needs it applied first.

BEGIN;

ALTER TABLE datasets
    ADD COLUMN injected text CHECK (injected <> '');  -- the synthetic catalogue's version its images were injected from; null: as delivered

ALTER TABLE processing_versions
    ADD COLUMN injected_run bigint UNIQUE REFERENCES runs (id),  -- the run of its injected side; null: it has none
    ADD CHECK (injected_run IS NULL OR (injected IS NOT NULL AND injected_run <> run));

ALTER TABLE admissions
    ADD COLUMN injected_admitted_at timestamp with time zone,  -- the same five of the arrival's image on the label's injected side; null: not taken there
    ADD COLUMN injected_state text CHECK (injected_state IN ('admitted', 'waiting', 'working', 'finished', 'failed')),
    ADD COLUMN injected_reason text,
    ADD COLUMN injected_finished_at timestamp with time zone,
    ADD COLUMN injected_changed_at timestamp with time zone,
    ADD CHECK ((injected_state IS NULL) = (injected_admitted_at IS NULL) AND (injected_state IS NULL) = (injected_changed_at IS NULL));

-- The runs of the cards injected-chain and corner-baselines (2026-12-30), found
-- by the copies their intakes read: every one of the 432, 1368, 1512 and 360
-- carries the mark of catalogue version 1. A database without them is not changed.
UPDATE datasets SET injected = '1' WHERE name IN (
    'injected-chain-injected-592f7e8',
    'corner-baselines-survey-injected-592f7e8',
    'corner-baselines-plane-injected-592f7e8',
    'corner-baselines-polar-injected-592f7e8');

COMMIT;
